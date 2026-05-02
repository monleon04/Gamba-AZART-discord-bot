import discord
from discord.ext import commands
import random
import sqlite3
import time
import os
import sys
import asyncio

TOKEN = os.getenv("DISCORD_BOT_TOKEN")
if not TOKEN:
    print("ERROR: DISCORD_BOT_TOKEN environment variable is not set.", file=sys.stderr)
    print("Please set the DISCORD_BOT_TOKEN secret in Replit Secrets.", file=sys.stderr)
    sys.exit(1)

DB_PATH = os.getenv("DB_PATH", "bot/gamba.db")

intents = discord.Intents.default()
intents.message_content = True

bot = commands.Bot(command_prefix="!", intents=intents)

conn = sqlite3.connect(DB_PATH)
cursor = conn.cursor()

cursor.execute("""
CREATE TABLE IF NOT EXISTS users (
    user_id INTEGER PRIMARY KEY,
    balance INTEGER DEFAULT 1000,
    xp INTEGER DEFAULT 0,
    last_daily INTEGER DEFAULT 0,
    last_rob INTEGER DEFAULT 0
)
""")
conn.commit()

# Добавляем колонку last_rob если её ещё нет (для существующих БД)
try:
    cursor.execute("ALTER TABLE users ADD COLUMN last_rob INTEGER DEFAULT 0")
    conn.commit()
except Exception:
    pass

# ---------------- ЛОББИ БАТЛОВ ----------------
# channel_id -> { participants: [{user_id, name, amount}], total_pot, message, task }
active_battles = {}

# ---------------- ДУЭЛИ ----------------
# challenged_user_id -> { challenger_id, challenger_name, amount, channel, message, task }
active_duels = {}

DUEL_WAIT = 60  # секунд на принятие вызова

BATTLE_WAIT = 30  # секунд ожидания

# ---------------- БАЗА ----------------

def get_user(user_id):
    cursor.execute("SELECT * FROM users WHERE user_id=?", (user_id,))
    user = cursor.fetchone()
    if user is None:
        cursor.execute("INSERT INTO users (user_id) VALUES (?)", (user_id,))
        conn.commit()
        return (user_id, 1000, 0, 0)
    return user

def update_balance(user_id, amount):
    cursor.execute("UPDATE users SET balance=? WHERE user_id=?", (amount, user_id))
    conn.commit()

def add_xp(user_id, amount):
    user = get_user(user_id)
    new_xp = user[2] + amount
    cursor.execute("UPDATE users SET xp=? WHERE user_id=?", (new_xp, user_id))
    conn.commit()

def get_level(xp):
    return xp // 100

# ---------------- ХЕЛПЕР: EMBED ЛОББИ ----------------

def build_battle_embed(battle, seconds_left=None):
    participants = battle["participants"]
    total_pot = battle["total_pot"]

    lines = []
    for i, p in enumerate(participants, 1):
        chance = round((p["amount"] / total_pot) * 100, 1) if total_pot > 0 else 0
        lines.append(f"**{i}.** {p['name']} — **{p['amount']:,} ₸** ({chance}% шанс)")

    desc = "\n".join(lines) if lines else "_Пока никого..._"

    if seconds_left is not None:
        footer = f"⏳ До старта: {seconds_left} сек | Пиши !ставкабатл <сумма>"
    else:
        footer = f"Участников: {len(participants)}"

    embed = discord.Embed(
        title="⚔️ СТАВКА БАТЛ — Лобби открыто!",
        description=desc,
        color=0xFFB800
    )
    embed.add_field(name="Общий банк", value=f"**{total_pot:,} ₸**", inline=True)
    embed.add_field(name="Участников", value=f"**{len(participants)}**", inline=True)
    embed.set_footer(text=footer)
    return embed

# ---------------- ТАЙМЕР БАТЛА ----------------

async def run_battle(channel_id, channel):
    await asyncio.sleep(BATTLE_WAIT)

    battle = active_battles.pop(channel_id, None)
    if battle is None:
        return

    participants = battle["participants"]
    total_pot = battle["total_pot"]
    lobby_msg = battle.get("message")

    # Если только один игрок — возврат ставки
    if len(participants) < 2:
        solo = participants[0]
        user = get_user(solo["user_id"])
        update_balance(solo["user_id"], user[1] + solo["amount"])

        embed = discord.Embed(
            title="⚔️ Батл отменён",
            description=f"Никто не присоединился. **{solo['name']}** получил свои **{solo['amount']:,} ₸** обратно.",
            color=0xAAAAAA
        )
        if lobby_msg:
            await lobby_msg.edit(embed=embed)
        else:
            await channel.send(embed=embed)
        return

    # Выбор победителя — шанс пропорционален ставке
    weights = [p["amount"] for p in participants]
    winner = random.choices(participants, weights=weights, k=1)[0]

    # Начисляем победителю весь банк
    winner_user = get_user(winner["user_id"])
    update_balance(winner["user_id"], winner_user[1] + total_pot)
    add_xp(winner["user_id"], 30 * len(participants))

    # Строим итоговый embed
    lines = []
    for p in participants:
        chance = round((p["amount"] / total_pot) * 100, 1)
        marker = "👑" if p["user_id"] == winner["user_id"] else "💀"
        lines.append(f"{marker} {p['name']} — **{p['amount']:,} ₸** ({chance}%)")

    embed = discord.Embed(
        title="⚔️ БАТЛ ЗАВЕРШЁН!",
        description="\n".join(lines),
        color=0xFFD700
    )
    embed.add_field(
        name="Победитель",
        value=f"👑 **{winner['name']}** забирает **{total_pot:,} ₸**!",
        inline=False
    )
    embed.set_footer(text=f"Шанс победы был: {round((winner['amount'] / total_pot) * 100, 1)}%")

    if lobby_msg:
        await lobby_msg.edit(embed=embed)
    else:
        await channel.send(embed=embed)

    await channel.send(f"🎉 <@{winner['user_id']}> победил и забирает **{total_pot:,} ₸**!")

# ---------------- СОБЫТИЯ ----------------

@bot.event
async def on_ready():
    print(f"Bot online: {bot.user} (ID: {bot.user.id})")
    print(f"Connected to {len(bot.guilds)} server(s)")

@bot.event
async def on_command_error(ctx, error):
    if isinstance(error, commands.MissingRequiredArgument):
        await ctx.send(f"❌ Не хватает аргумента: `{error.param.name}`")
    elif isinstance(error, commands.BadArgument):
        await ctx.send("❌ Неверный аргумент. Укажи число.")
    elif isinstance(error, commands.CommandNotFound):
        pass
    else:
        print(f"Error in command {ctx.command}: {error}")

# ---------------- КОМАНДЫ ----------------

@bot.command()
async def баланс(ctx):
    user = get_user(ctx.author.id)
    level = get_level(user[2])
    embed = discord.Embed(title="💰 Баланс", color=0xFFB800)
    embed.set_author(name=ctx.author.display_name, icon_url=ctx.author.display_avatar.url)
    embed.add_field(name="Тенге", value=f"**{user[1]:,}** ₸", inline=True)
    embed.add_field(name="Уровень", value=f"**{level}**", inline=True)
    embed.add_field(name="XP", value=f"**{user[2]}** / {(level + 1) * 100}", inline=True)
    await ctx.send(embed=embed)

@bot.command()
async def ставка(ctx, amount: int):
    user = get_user(ctx.author.id)
    balance = user[1]

    if amount <= 0:
        return await ctx.send("❌ Ставка должна быть больше 0")
    if amount > balance:
        return await ctx.send(f"❌ Недостаточно средств. У тебя: **{balance:,} ₸**")

    roll = random.random()

    if roll < 0.40:
        balance -= amount
        result = f"💀 Проигрыш **-{amount:,} ₸**"
        color = 0xFF4444
    elif roll < 0.75:
        win = int(amount * 1.5)
        balance += win
        result = f"🎉 x1.5 — **+{win:,} ₸**"
        color = 0x44FF88
    elif roll < 0.95:
        win = amount * 2
        balance += win
        result = f"🔥 x2 — **+{win:,} ₸**"
        color = 0xFF8C00
    else:
        win = amount * 5
        balance += win
        result = f"💎 JACKPOT x5 — **+{win:,} ₸**"
        color = 0xFFD700

    update_balance(ctx.author.id, balance)
    add_xp(ctx.author.id, 10)

    embed = discord.Embed(description=result, color=color)
    embed.set_footer(text=f"Баланс: {balance:,} ₸")
    await ctx.send(embed=embed)

@bot.command()
async def слот(ctx, amount: int):
    user = get_user(ctx.author.id)
    balance = user[1]

    if amount <= 0:
        return await ctx.send("❌ Ставка должна быть больше 0")
    if amount > balance:
        return await ctx.send(f"❌ Недостаточно средств. У тебя: **{balance:,} ₸**")

    symbols = ["🍒", "🍋", "💎", "7️⃣"]
    result = [random.choice(symbols) for _ in range(3)]
    display = " | ".join(result)

    if result.count(result[0]) == 3:
        win = amount * 4
        balance += win
        msg = f"**ДЖЕКПОТ! +{win:,} ₸**"
        color = 0xFFD700
    elif len(set(result)) == 2:
        win = amount * 2
        balance += win
        msg = f"**Две пары! +{win:,} ₸**"
        color = 0xFF8C00
    else:
        balance -= amount
        msg = f"**Проигрыш -{amount:,} ₸**"
        color = 0xFF4444

    update_balance(ctx.author.id, balance)
    add_xp(ctx.author.id, 15)

    embed = discord.Embed(title=f"🎰  {display}", description=msg, color=color)
    embed.set_footer(text=f"Баланс: {balance:,} ₸")
    await ctx.send(embed=embed)

@bot.command()
async def кейс(ctx):
    user = get_user(ctx.author.id)
    balance = user[1]
    cost = 200

    if balance < cost:
        return await ctx.send(f"❌ Нужно **{cost} ₸** для открытия кейса. У тебя: **{balance:,} ₸**")

    balance -= cost
    reward = random.choices(
        [0, 100, 300, 700, 2000],
        weights=[35, 30, 20, 10, 5]
    )[0]

    balance += reward
    update_balance(ctx.author.id, balance)
    add_xp(ctx.author.id, 20)

    if reward == 0:
        msg, color = f"🎁 Пусто... Потерял **{cost} ₸**", 0xFF4444
    elif reward < 300:
        msg, color = f"🎁 Обычный приз: **+{reward} ₸**", 0xAAAAAA
    elif reward < 700:
        msg, color = f"🎁 Редкий приз: **+{reward} ₸**", 0x4488FF
    elif reward < 2000:
        msg, color = f"🎁 Эпик: **+{reward} ₸**", 0xAA44FF
    else:
        msg, color = f"💎 ЛЕГЕНДАРНЫЙ ДРОП: **+{reward} ₸**", 0xFFD700

    embed = discord.Embed(description=msg, color=color)
    embed.set_footer(text=f"Баланс: {balance:,} ₸")
    await ctx.send(embed=embed)

@bot.command()
async def daily(ctx):
    user = get_user(ctx.author.id)
    now = int(time.time())
    cooldown = 86400

    remaining = cooldown - (now - user[3])
    if remaining > 0:
        hours = remaining // 3600
        minutes = (remaining % 3600) // 60
        return await ctx.send(f"⏳ Следующий daily через **{hours}ч {minutes}м**")

    reward = random.randint(200, 500)
    cursor.execute(
        "UPDATE users SET balance=balance+?, last_daily=? WHERE user_id=?",
        (reward, now, ctx.author.id)
    )
    conn.commit()

    embed = discord.Embed(
        title="🧧 Daily награда!",
        description=f"Ты получил **+{reward:,} ₸**",
        color=0x44FF88
    )
    embed.set_footer(text="Возвращайся завтра за новой наградой")
    await ctx.send(embed=embed)

@bot.command()
async def топ(ctx):
    cursor.execute("SELECT user_id, balance FROM users ORDER BY balance DESC LIMIT 10")
    top = cursor.fetchall()

    if not top:
        return await ctx.send("Таблица пуста")

    embed = discord.Embed(title="🏆 Топ 10 богатейших", color=0xFFB800)
    lines = []
    medals = ["🥇", "🥈", "🥉"]

    for i, (uid, bal) in enumerate(top, 1):
        try:
            member = await bot.fetch_user(uid)
            name = member.name
        except Exception:
            name = f"User#{uid}"

        prefix = medals[i - 1] if i <= 3 else f"**{i}.**"
        lines.append(f"{prefix} {name} — **{bal:,} ₸**")

    embed.description = "\n".join(lines)
    await ctx.send(embed=embed)

@bot.command()
async def перевести(ctx, member: discord.Member, amount: int):
    if member.bot:
        return await ctx.send("❌ Нельзя переводить боту")
    if member == ctx.author:
        return await ctx.send("❌ Нельзя переводить самому себе")
    if amount <= 0:
        return await ctx.send("❌ Сумма должна быть больше 0")

    sender = get_user(ctx.author.id)
    receiver = get_user(member.id)

    if sender[1] < amount:
        return await ctx.send(f"❌ Недостаточно средств. У тебя: **{sender[1]:,} ₸**")

    update_balance(ctx.author.id, sender[1] - amount)
    update_balance(member.id, receiver[1] + amount)

    embed = discord.Embed(
        title="💸 Перевод выполнен",
        description=f"{ctx.author.mention} → {member.mention}\n**{amount:,} ₸**",
        color=0x44BBFF
    )
    await ctx.send(embed=embed)

# ---------------- СТАВКА БАТЛ ----------------

@bot.command(name="ставкабатл")
async def ставкабатл(ctx, amount: int):
    channel_id = ctx.channel.id
    user = get_user(ctx.author.id)
    balance = user[1]

    if amount <= 0:
        return await ctx.send("❌ Ставка должна быть больше 0")
    if amount > balance:
        return await ctx.send(f"❌ Недостаточно средств. У тебя: **{balance:,} ₸**")

    # Если лобби уже существует в этом канале
    if channel_id in active_battles:
        battle = active_battles[channel_id]

        # Проверяем: уже участвует?
        if any(p["user_id"] == ctx.author.id for p in battle["participants"]):
            return await ctx.send(f"❌ {ctx.author.mention}, ты уже в этом батле!")

        # Списываем ставку
        update_balance(ctx.author.id, balance - amount)
        battle["participants"].append({
            "user_id": ctx.author.id,
            "name": ctx.author.display_name,
            "amount": amount
        })
        battle["total_pot"] += amount

        # Обновляем embed лобби
        embed = build_battle_embed(battle, seconds_left="<30")
        if battle.get("message"):
            await battle["message"].edit(embed=embed)

        await ctx.send(f"✅ **{ctx.author.display_name}** вошёл в батл со ставкой **{amount:,} ₸**!")
        return

    # Создаём новое лобби
    update_balance(ctx.author.id, balance - amount)

    battle = {
        "participants": [{
            "user_id": ctx.author.id,
            "name": ctx.author.display_name,
            "amount": amount
        }],
        "total_pot": amount,
        "message": None,
        "task": None
    }
    active_battles[channel_id] = battle

    embed = build_battle_embed(battle, seconds_left=BATTLE_WAIT)
    msg = await ctx.send(embed=embed)
    battle["message"] = msg

    # Живой обратный отсчёт каждые 10 секунд
    async def countdown_updates():
        for remaining in [20, 10]:
            await asyncio.sleep(10)
            if channel_id not in active_battles:
                return
            current = active_battles[channel_id]
            upd_embed = build_battle_embed(current, seconds_left=remaining)
            try:
                await msg.edit(embed=upd_embed)
            except Exception:
                pass

    task = asyncio.create_task(run_battle(channel_id, ctx.channel))
    asyncio.create_task(countdown_updates())
    battle["task"] = task

    await ctx.send(
        f"⚔️ **{ctx.author.display_name}** открыл батл на **{amount:,} ₸**!\n"
        f"Пиши `!ставкабатл <сумма>` чтобы войти. Старт через **{BATTLE_WAIT} сек**!"
    )

# ---------------- ДУЭЛЬ ----------------

async def duel_timeout(challenged_id, channel):
    await asyncio.sleep(DUEL_WAIT)

    duel = active_duels.pop(challenged_id, None)
    if duel is None:
        return

    # Возвращаем деньги вызывающему
    ch_user = get_user(duel["challenger_id"])
    update_balance(duel["challenger_id"], ch_user[1] + duel["amount"])

    embed = discord.Embed(
        title="⚔️ Дуэль отменена",
        description=(
            f"<@{challenged_id}> не принял вызов за **{DUEL_WAIT} сек**.\n"
            f"**{duel['challenger_name']}** получил **{duel['amount']:,} ₸** обратно."
        ),
        color=0xAAAAAA
    )
    try:
        if duel.get("message"):
            await duel["message"].edit(embed=embed)
        else:
            await channel.send(embed=embed)
    except Exception:
        pass


@bot.command(name="дуэль")
async def дуэль(ctx, member: discord.Member, amount: int):
    if member.bot:
        return await ctx.send("❌ Нельзя вызвать бота на дуэль")
    if member == ctx.author:
        return await ctx.send("❌ Нельзя вызвать самого себя")
    if amount <= 0:
        return await ctx.send("❌ Ставка должна быть больше 0")

    # Проверяем, нет ли у вызываемого уже активной дуэли
    if member.id in active_duels:
        return await ctx.send(f"❌ У {member.display_name} уже есть активный вызов на дуэль")

    challenger = get_user(ctx.author.id)
    challenged = get_user(member.id)

    if challenger[1] < amount:
        return await ctx.send(f"❌ Недостаточно средств. У тебя: **{challenger[1]:,} ₸**")
    if challenged[1] < amount:
        return await ctx.send(f"❌ У {member.display_name} недостаточно средств для такой ставки")

    # Списываем со счёта вызывающего сразу
    update_balance(ctx.author.id, challenger[1] - amount)

    embed = discord.Embed(
        title="⚔️ Вызов на дуэль!",
        description=(
            f"{ctx.author.mention} вызывает {member.mention} на дуэль!\n\n"
            f"Ставка: **{amount:,} ₸**\n"
            f"Банк: **{amount * 2:,} ₸**\n\n"
            f"Победитель определяется случайно — шанс **50/50**.\n\n"
            f"{member.mention}, пиши `!принять` или `!отклонить`"
        ),
        color=0xFF4444
    )
    embed.set_footer(text=f"⏳ Вызов действует {DUEL_WAIT} сек")
    msg = await ctx.send(embed=embed)

    duel = {
        "challenger_id": ctx.author.id,
        "challenger_name": ctx.author.display_name,
        "challenged_name": member.display_name,
        "amount": amount,
        "channel": ctx.channel,
        "message": msg,
        "task": None
    }
    active_duels[member.id] = duel
    task = asyncio.create_task(duel_timeout(member.id, ctx.channel))
    duel["task"] = task


@bot.command(name="принять")
async def принять(ctx):
    duel = active_duels.pop(ctx.author.id, None)
    if duel is None:
        return await ctx.send(f"❌ {ctx.author.mention}, у тебя нет активного вызова на дуэль")

    # Отменяем таймаут
    if duel.get("task"):
        duel["task"].cancel()

    challenged = get_user(ctx.author.id)
    amount = duel["amount"]

    if challenged[1] < amount:
        # Возвращаем вызывающему и отменяем
        ch_user = get_user(duel["challenger_id"])
        update_balance(duel["challenger_id"], ch_user[1] + amount)
        return await ctx.send(f"❌ Недостаточно средств для принятия дуэли. Вызов отменён.")

    # Списываем со счёта принявшего
    update_balance(ctx.author.id, challenged[1] - amount)

    total_pot = amount * 2

    # Розыгрыш 50/50
    winner_id, loser_id, winner_name, loser_name = (
        (ctx.author.id, duel["challenger_id"], ctx.author.display_name, duel["challenger_name"])
        if random.random() < 0.5 else
        (duel["challenger_id"], ctx.author.id, duel["challenger_name"], ctx.author.display_name)
    )

    winner_user = get_user(winner_id)
    update_balance(winner_id, winner_user[1] + total_pot)
    add_xp(winner_id, 50)

    embed = discord.Embed(
        title="⚔️ Дуэль завершена!",
        color=0xFFD700
    )
    embed.add_field(
        name="Участники",
        value=(
            f"👑 **{winner_name}** — победил!\n"
            f"💀 **{loser_name}** — проиграл"
        ),
        inline=False
    )
    embed.add_field(
        name="Приз",
        value=f"**{total_pot:,} ₸** → {winner_name}",
        inline=False
    )

    if duel.get("message"):
        await duel["message"].edit(embed=embed)
    else:
        await ctx.send(embed=embed)

    await ctx.send(f"🏆 <@{winner_id}> победил в дуэли и забирает **{total_pot:,} ₸**!")


@bot.command(name="отклонить")
async def отклонить(ctx):
    duel = active_duels.pop(ctx.author.id, None)
    if duel is None:
        return await ctx.send(f"❌ {ctx.author.mention}, у тебя нет активного вызова на дуэль")

    if duel.get("task"):
        duel["task"].cancel()

    # Возвращаем деньги вызывающему
    ch_user = get_user(duel["challenger_id"])
    update_balance(duel["challenger_id"], ch_user[1] + duel["amount"])

    embed = discord.Embed(
        title="⚔️ Дуэль отклонена",
        description=(
            f"**{ctx.author.display_name}** отклонил вызов.\n"
            f"**{duel['challenger_name']}** получил **{duel['amount']:,} ₸** обратно."
        ),
        color=0xAAAAAA
    )
    if duel.get("message"):
        await duel["message"].edit(embed=embed)
    else:
        await ctx.send(embed=embed)


# ---------------- ОГРАБЛЕНИЕ ----------------

ROB_COOLDOWN = 86400       # 24 часа
ROB_SUCCESS_CHANCE = 0.50  # 50% успеха
ROB_PENALTY_PCT   = 0.08   # штраф при провале — 8% твоего баланса

@bot.command(name="ограбление")
async def ограбление(ctx, member: discord.Member):
    if member.bot:
        return await ctx.send("❌ Нельзя грабить бота")
    if member == ctx.author:
        return await ctx.send("❌ Нельзя грабить самого себя")

    robber  = get_user(ctx.author.id)
    victim  = get_user(member.id)
    now     = int(time.time())

    # Кулдаун — last_rob хранится в индексе 4
    last_rob = robber[4] if len(robber) > 4 else 0
    remaining = ROB_COOLDOWN - (now - last_rob)
    if remaining > 0:
        hours   = remaining // 3600
        minutes = (remaining % 3600) // 60
        return await ctx.send(
            f"⏳ {ctx.author.mention}, следующее ограбление через **{hours}ч {minutes}м**"
        )

    if victim[1] <= 0:
        return await ctx.send(f"❌ У {member.display_name} нет денег — грабить нечего")

    # Обновляем время последнего ограбления
    cursor.execute(
        "UPDATE users SET last_rob=? WHERE user_id=?",
        (now, ctx.author.id)
    )
    conn.commit()

    if random.random() < ROB_SUCCESS_CHANCE:
        # Успех — крадём случайный % от 1 до 10
        pct    = random.uniform(0.01, 0.10)
        stolen = max(1, int(victim[1] * pct))

        update_balance(ctx.author.id, robber[1] + stolen)
        update_balance(member.id,     victim[1] - stolen)
        add_xp(ctx.author.id, 25)

        embed = discord.Embed(
            title="🦹 Ограбление удалось!",
            description=(
                f"{ctx.author.mention} обчистил карманы {member.mention}!\n\n"
                f"Украдено: **{stolen:,} ₸** ({round(pct * 100, 1)}% баланса)\n"
                f"Баланс жертвы: **{victim[1] - stolen:,} ₸**"
            ),
            color=0x44FF88
        )
        embed.set_footer(text="Следующее ограбление доступно через 24ч")
    else:
        # Провал — теряем % от своего баланса
        penalty = max(1, int(robber[1] * ROB_PENALTY_PCT))
        new_bal = max(0, robber[1] - penalty)
        update_balance(ctx.author.id, new_bal)

        embed = discord.Embed(
            title="🚨 Ограбление провалилось!",
            description=(
                f"{ctx.author.mention} попытался ограбить {member.mention}... и попался!\n\n"
                f"Штраф: **-{penalty:,} ₸** ({int(ROB_PENALTY_PCT * 100)}% твоего баланса)\n"
                f"Твой баланс: **{new_bal:,} ₸**"
            ),
            color=0xFF4444
        )
        embed.set_footer(text="Следующее ограбление доступно через 24ч")

    await ctx.send(embed=embed)


# ---------------- ПОМОЩЬ ----------------

@bot.command(name="помощь")
async def помощь(ctx):
    embed = discord.Embed(title="📋 Команды AZART", color=0xFFB800)
    embed.add_field(
        name="Экономика",
        value=(
            "`!баланс` — посмотреть баланс и уровень\n"
            "`!daily` — ежедневная награда (200–500 ₸)\n"
            "`!перевести @user <сумма>` — перевод\n"
            "`!топ` — таблица лидеров"
        ),
        inline=False
    )
    embed.add_field(
        name="Казино",
        value=(
            "`!ставка <сумма>` — ставка (x1.5 / x2 / x5)\n"
            "`!слот <сумма>` — слот-машина (x2 / x4)\n"
            "`!кейс` — открыть кейс за 200 ₸"
        ),
        inline=False
    )
    embed.add_field(
        name="Батлы",
        value=(
            "`!ставкабатл <сумма>` — создать или войти в батл\n"
            "Лобби ждёт **30 сек**, затем случайный победитель\n"
            "Чем больше ставка — тем выше шанс победить!"
        ),
        inline=False
    )
    embed.add_field(
        name="Дуэли",
        value=(
            "`!дуэль @user <сумма>` — вызвать на дуэль\n"
            "`!принять` — принять вызов\n"
            "`!отклонить` — отклонить вызов\n"
            "Шанс **50/50**, победитель забирает весь банк"
        ),
        inline=False
    )
    embed.add_field(
        name="Ограбление",
        value=(
            "`!ограбление @user` — ограбить игрока\n"
            "Успех: крадёшь **1–10%** баланса жертвы\n"
            "Провал: теряешь **8%** своего баланса\n"
            "Кулдаун: раз в **24 часа**"
        ),
        inline=False
    )
    embed.set_footer(text="Удачи! 🎰")
    await ctx.send(embed=embed)

# ---------------- XP ЗА СООБЩЕНИЯ ----------------

@bot.event
async def on_message(message):
    if message.author.bot:
        return
    add_xp(message.author.id, random.randint(1, 5))
    await bot.process_commands(message)

# ---------------- ЗАПУСК ----------------

bot.run(TOKEN)
