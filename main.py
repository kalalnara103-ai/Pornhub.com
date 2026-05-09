import discord
from discord.ui import Select, View, Button
import aiosqlite
import os
import asyncio
from datetime import datetime, timezone
from dotenv import load_dotenv

load_dotenv()

TOKEN = os.getenv("DISCORD_BOT_TOKEN")
BOT_OWNER_IDS = [i.strip() for i in os.getenv("BOT_OWNER_ID", "").split(",") if i.strip()]
DB_PATH = "justframe.db"

intents = discord.Intents.default()
intents.members = True
intents.message_content = True
intents.guilds = True

bot = discord.Client(intents=intents)

# ─── DB SETUP ────────────────────────────────────────────────────────────────

async def init_db():
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            CREATE TABLE IF NOT EXISTS bot_admins (
                user_id TEXT NOT NULL,
                guild_id TEXT NOT NULL,
                role TEXT NOT NULL DEFAULT 'mod',
                added_by TEXT NOT NULL,
                added_at TEXT NOT NULL,
                PRIMARY KEY (user_id, guild_id)
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS blacklist (
                user_id TEXT NOT NULL,
                guild_id TEXT NOT NULL,
                added_by TEXT NOT NULL,
                added_at TEXT NOT NULL,
                username TEXT,
                added_by_username TEXT,
                PRIMARY KEY (user_id, guild_id)
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS no_roles (
                user_id TEXT NOT NULL,
                guild_id TEXT NOT NULL,
                applied_by TEXT NOT NULL,
                applied_at TEXT NOT NULL,
                expires_at TEXT,
                reason TEXT,
                saved_roles TEXT NOT NULL DEFAULT '',
                is_permanent INTEGER NOT NULL DEFAULT 0,
                active INTEGER NOT NULL DEFAULT 1,
                PRIMARY KEY (user_id, guild_id)
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS log_channels (
                guild_id TEXT NOT NULL,
                log_type TEXT NOT NULL,
                channel_id TEXT NOT NULL,
                PRIMARY KEY (guild_id, log_type)
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS frecover_roles (
                guild_id TEXT NOT NULL,
                role_id TEXT NOT NULL,
                added_by TEXT NOT NULL,
                added_at TEXT NOT NULL,
                PRIMARY KEY (guild_id, role_id)
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS frecover_settings (
                guild_id TEXT NOT NULL PRIMARY KEY,
                enabled INTEGER NOT NULL DEFAULT 0
            )
        """)
        await db.commit()

# ─── HELPERS ─────────────────────────────────────────────────────────────────

def ts(dt: datetime) -> str:
    return f"<t:{int(dt.timestamp())}:F>"

def ts_r(dt: datetime) -> str:
    return f"<t:{int(dt.timestamp())}:R>"

def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()

def parse_iso(s: str) -> datetime:
    return datetime.fromisoformat(s)

def discord_ts(unix: int) -> str:
    return f"<t:{unix}:F>"

async def get_bot_role(user_id: str, guild_id: str) -> str | None:
    if user_id in BOT_OWNER_IDS:
        return "owner"
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT role FROM bot_admins WHERE user_id=? AND guild_id=?",
            (user_id, guild_id)
        ) as cur:
            row = await cur.fetchone()
            return row[0] if row else None

async def is_owner(user_id: str, guild_id: str) -> bool:
    return (await get_bot_role(user_id, guild_id)) == "owner"

async def is_admin(user_id: str, guild_id: str) -> bool:
    role = await get_bot_role(user_id, guild_id)
    return role in ("owner", "admin")

async def is_mod(user_id: str, guild_id: str) -> bool:
    role = await get_bot_role(user_id, guild_id)
    return role in ("owner", "admin", "mod")

async def send_log(guild: discord.Guild, log_type: str, embed: discord.Embed):
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT channel_id FROM log_channels WHERE guild_id=? AND log_type=?",
            (str(guild.id), log_type)
        ) as cur:
            row = await cur.fetchone()
    if not row:
        return
    channel = guild.get_channel(int(row[0]))
    if channel and isinstance(channel, discord.TextChannel):
        try:
            await channel.send(embed=embed)
        except Exception:
            pass

async def ensure_role(guild: discord.Guild, name: str, color: discord.Color = discord.Color.light_grey()) -> discord.Role:
    role = discord.utils.get(guild.roles, name=name)
    if not role:
        role = await guild.create_role(name=name, color=color)
    return role

async def ensure_server_owner_is_bot_owner(guild: discord.Guild):
    owner_id = str(guild.owner_id)
    if owner_id in BOT_OWNER_IDS:
        return
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT OR IGNORE INTO bot_admins (user_id, guild_id, role, added_by, added_at) VALUES (?,?,?,?,?)",
            (owner_id, str(guild.id), "owner", "system", now_iso())
        )
        await db.commit()

# ─── EMBEDS ──────────────────────────────────────────────────────────────────

def embed_success(title: str, desc: str = "") -> discord.Embed:
    e = discord.Embed(title=f"✅ {title}", description=desc, color=0x57f287)
    e.timestamp = datetime.now(timezone.utc)
    return e

def embed_error(title: str, desc: str = "") -> discord.Embed:
    e = discord.Embed(title=f"❌ {title}", description=desc, color=0xed4245)
    e.timestamp = datetime.now(timezone.utc)
    return e

def embed_info(title: str, desc: str = "") -> discord.Embed:
    e = discord.Embed(title=f"✏️ {title}", description=desc, color=0x5865f2)
    e.timestamp = datetime.now(timezone.utc)
    return e

# ─── NO ROLES ────────────────────────────────────────────────────────────────

async def apply_no_roles(member: discord.Member, applied_by: str, reason: str, duration_ms: int | None) -> str:
    no_roles_role = await ensure_role(member.guild, "No Roles")

    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT active FROM no_roles WHERE user_id=? AND guild_id=?",
            (str(member.id), str(member.guild.id))
        ) as cur:
            row = await cur.fetchone()
        if row and row[0] == 1:
            return "exists"

    manageable = [r for r in member.roles if r != member.guild.default_role and r.name != "No Roles" and r.managed == False]
    saved_roles = ",".join(str(r.id) for r in manageable)

    try:
        await member.remove_roles(*manageable, reason="No Roles applied")
    except Exception:
        pass
    try:
        await member.add_roles(no_roles_role, reason="No Roles applied")
    except Exception:
        pass

    expires_at = None
    if duration_ms:
        expires_at = datetime.fromtimestamp((datetime.now(timezone.utc).timestamp() * 1000 + duration_ms) / 1000, tz=timezone.utc).isoformat()

    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            INSERT INTO no_roles (user_id, guild_id, applied_by, applied_at, expires_at, reason, saved_roles, is_permanent, active)
            VALUES (?,?,?,?,?,?,?,?,1)
            ON CONFLICT(user_id, guild_id) DO UPDATE SET
                applied_by=excluded.applied_by,
                applied_at=excluded.applied_at,
                expires_at=excluded.expires_at,
                reason=excluded.reason,
                saved_roles=excluded.saved_roles,
                is_permanent=excluded.is_permanent,
                active=1
        """, (
            str(member.id), str(member.guild.id),
            applied_by, now_iso(), expires_at, reason,
            saved_roles, 0 if duration_ms else 1
        ))
        await db.commit()

    return "ok"

async def remove_no_roles(member: discord.Member, removed_by: str, restore_original: bool) -> dict | None:
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT * FROM no_roles WHERE user_id=? AND guild_id=? AND active=1",
            (str(member.id), str(member.guild.id))
        ) as cur:
            row = await cur.fetchone()
        if not row:
            return None

        columns = [d[0] for d in cur.description] if cur.description else []

    record = dict(zip(["user_id","guild_id","applied_by","applied_at","expires_at","reason","saved_roles","is_permanent","active"], row))

    no_roles_role = discord.utils.get(member.guild.roles, name="No Roles")
    if no_roles_role and no_roles_role in member.roles:
        try:
            await member.remove_roles(no_roles_role, reason="No Roles removed")
        except Exception:
            pass

    restored = []
    if restore_original and record["saved_roles"]:
        for rid in record["saved_roles"].split(","):
            if rid:
                role = member.guild.get_role(int(rid))
                if role:
                    try:
                        await member.add_roles(role, reason="Roles restored")
                        restored.append(str(role.id))
                    except Exception:
                        pass
    else:
        just_role = await ensure_role(member.guild, "just")
        try:
            await member.add_roles(just_role, reason="No Roles removed — given just role")
            restored.append(str(just_role.id))
        except Exception:
            pass

    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "UPDATE no_roles SET active=0 WHERE user_id=? AND guild_id=?",
            (str(member.id), str(member.guild.id))
        )
        await db.commit()

    return {"record": record, "restored": restored}

# ─── VIEWS ───────────────────────────────────────────────────────────────────

class DurationSelect(Select):
    def __init__(self):
        options = [
            discord.SelectOption(label="🕐 1 Day", description="Apply No-Roles for 1 day", value="1d"),
            discord.SelectOption(label="📅 2 Days", description="Apply No-Roles for 2 days", value="2d"),
            discord.SelectOption(label="🗓️ 3 Days", description="Apply No-Roles for 3 days", value="3d"),
            discord.SelectOption(label="♾️ Permanent", description="Apply No-Roles permanently", value="permanent"),
        ]
        super().__init__(placeholder="Select no-roles duration...", options=options)

    async def callback(self, interaction: discord.Interaction):
        self.view.duration_value = self.values[0]
        self.view.stop()
        await interaction.response.defer()

class DurationView(View):
    def __init__(self, author_id: int):
        super().__init__(timeout=30)
        self.duration_value = None
        self.author_id = author_id
        self.add_item(DurationSelect())

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return interaction.user.id == self.author_id

class ReasonSelect(Select):
    def __init__(self):
        options = [
            discord.SelectOption(label="مشكله شخصيه", value="مشكله شخصيه"),
            discord.SelectOption(label="صور شخصيه", value="صور شخصيه"),
            discord.SelectOption(label="سبام", value="سبام"),
            discord.SelectOption(label="مكلبه", value="مكلبه"),
            discord.SelectOption(label="أخرى (اكتب السبب)", value="other"),
        ]
        super().__init__(placeholder="Select a reason...", options=options)

    async def callback(self, interaction: discord.Interaction):
        self.view.reason_value = self.values[0]
        self.view.stop()
        await interaction.response.defer()

class ReasonView(View):
    def __init__(self, author_id: int):
        super().__init__(timeout=60)
        self.reason_value = None
        self.author_id = author_id
        self.add_item(ReasonSelect())

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return interaction.user.id == self.author_id

# ─── COMMAND HANDLERS ────────────────────────────────────────────────────────

async def cmd_add_no_roles(message: discord.Message, args: list[str]):
    guild = message.guild
    author_id = str(message.author.id)
    guild_id = str(guild.id)

    if not await is_mod(author_id, guild_id):
        return await message.reply(embed=embed_error("No Permission", "You don't have permission to use this command."))

    if not args:
        return await message.reply(embed=embed_error("Missing Argument", "Usage: `kaddnoroles <@user|userId>`"))

    target_id = args[0].strip("<@!>").replace(">", "")
    try:
        target = await guild.fetch_member(int(target_id))
    except Exception:
        return await message.reply(embed=embed_error("User Not Found", "Could not find this user in the server."))

    author_role = await get_bot_role(author_id, guild_id)
    target_role = await get_bot_role(str(target.id), guild_id)

    if target_role == "owner" or \
       (target_role == "admin" and author_role != "owner") or \
       (target_role == "mod" and author_role == "mod"):
        return await message.reply(embed=embed_error("Not Allowed", "You cannot apply No-Roles to someone with equal or higher bot rank."))

    dur_view = DurationView(message.author.id)
    reply = await message.reply(embed=embed_info("Apply No-Roles", f"Choose duration for applying No-Roles to {target.mention}."), view=dur_view)

    await dur_view.wait()
    if dur_view.duration_value is None:
        return await reply.edit(embed=embed_error("Timed Out", "Duration not selected."), view=None)

    val = dur_view.duration_value
    duration_ms = None
    duration_label = "Permanent"
    if val == "1d": duration_ms = 86400000; duration_label = "1 day"
    elif val == "2d": duration_ms = 172800000; duration_label = "2 days"
    elif val == "3d": duration_ms = 259200000; duration_label = "3 days"

    reason_view = ReasonView(message.author.id)
    await reply.edit(embed=embed_info("Select Reason", f"Choose a reason for No-Roles on {target.mention} ({duration_label})."), view=reason_view)
    await reason_view.wait()

    if reason_view.reason_value is None:
        return await reply.edit(embed=embed_error("Timed Out", "No reason selected."), view=None)

    reason = reason_view.reason_value
    if reason == "other":
        await reply.edit(embed=embed_info("Type Reason", "Please type the reason in your next message (60 seconds)."), view=None)

        def check(m):
            return m.author.id == message.author.id and m.channel.id == message.channel.id

        try:
            reason_msg = await bot.wait_for("message", check=check, timeout=60)
            reason = reason_msg.content
            await reason_msg.delete()
        except asyncio.TimeoutError:
            return await reply.edit(embed=embed_error("Timed Out", "No reason provided."), view=None)

    result = await apply_no_roles(target, author_id, reason, duration_ms)
    if result == "exists":
        return await reply.edit(embed=embed_info("Already Restricted", f"{target.mention} already has an active No-Roles restriction."), view=None)

    author_bot_role = await get_bot_role(author_id, guild_id)
    role_label = f"({author_bot_role.capitalize()})" if author_bot_role else ""
    highest = target.top_role.name if target.top_role else "—"

    e = embed_info("No-Roles Applied", f"{target.mention} is now restricted.")
    e.add_field(name="👤 User", value=target.mention, inline=True)
    e.add_field(name="🛡️ Applied By", value=f"{message.author.mention} {role_label}", inline=True)
    e.add_field(name="📅 Applied On", value=ts(datetime.now(timezone.utc)), inline=False)
    e.add_field(name="⏳ Duration", value=duration_label, inline=True)
    e.add_field(name="🛡️ Highest Role", value=highest, inline=True)
    e.add_field(name="📝 Reason", value=reason, inline=False)
    await reply.edit(embed=e, view=None)
    await send_log(guild, "noroles", e)

    if duration_ms:
        async def auto_expire():
            await asyncio.sleep(duration_ms / 1000)
            try:
                m = await guild.fetch_member(target.id)
                res = await remove_no_roles(m, "auto-expire", True)
                if res:
                    restored_names = ", ".join(guild.get_role(int(r)).name for r in res["restored"] if guild.get_role(int(r))) or "none"
                    exp_e = embed_success("No-Roles Expired", f"{m.mention}'s restriction has expired.")
                    exp_e.add_field(name="🟢 Restored Roles", value=restored_names)
                    await send_log(guild, "noroles", exp_e)
            except Exception:
                pass
        asyncio.create_task(auto_expire())

async def cmd_remove_no_roles(message: discord.Message, args: list[str]):
    guild = message.guild
    author_id = str(message.author.id)
    guild_id = str(guild.id)

    if not await is_mod(author_id, guild_id):
        return await message.reply(embed=embed_error("No Permission", "You don't have permission."))

    if not args:
        return await message.reply(embed=embed_error("Missing Argument", "Usage: `kremovenoroles <@user|userId>`"))

    target_id = args[0].strip("<@!>").replace(">", "")
    try:
        target = await guild.fetch_member(int(target_id))
    except Exception:
        return await message.reply(embed=embed_error("User Not Found", "Could not find this user."))

    result = await remove_no_roles(target, author_id, False)
    if not result:
        return await message.reply(embed=embed_error("Not Found", f"{target.mention} does not have an active No-Roles restriction."))

    rec = result["record"]
    restored_names = ", ".join(guild.get_role(int(r)).name for r in result["restored"] if guild.get_role(int(r))) or "none"
    is_perm = rec["is_permanent"]
    expires_at = rec["expires_at"]
    duration_str = "Permanent" if is_perm else (ts_r(parse_iso(expires_at)) if expires_at else "—")

    e = embed_success("No-Roles Removed", f"{target.mention} is no longer restricted.")
    e.add_field(name="👤 User", value=target.mention, inline=True)
    e.add_field(name="🛡️ Removed By", value=message.author.mention, inline=True)
    e.add_field(name="📅 Removed On", value=ts(datetime.now(timezone.utc)), inline=False)
    e.add_field(name="⏳ Original Duration", value=duration_str, inline=True)
    e.add_field(name="🟢 Given Role", value=restored_names, inline=True)
    e.add_field(name="📝 Reason", value=rec["reason"] or "—", inline=False)
    await message.reply(embed=e)
    await send_log(guild, "noroles", e)

async def cmd_clear_no_roles(message: discord.Message):
    guild = message.guild
    author_id = str(message.author.id)
    guild_id = str(guild.id)

    if not await is_owner(author_id, guild_id):
        return await message.reply(embed=embed_error("No Permission", "Only bot owners can use this command."))

    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT user_id FROM no_roles WHERE guild_id=? AND active=1",
            (guild_id,)
        ) as cur:
            rows = await cur.fetchall()

    if not rows:
        return await message.reply(embed=embed_info("No-Roles Cleared", "No active No-Roles restrictions found."))

    count = 0
    for (uid,) in rows:
        try:
            member = await guild.fetch_member(int(uid))
            await remove_no_roles(member, author_id, False)
        except Exception:
            async with aiosqlite.connect(DB_PATH) as db:
                await db.execute("UPDATE no_roles SET active=0 WHERE user_id=? AND guild_id=?", (uid, guild_id))
                await db.commit()
        count += 1

    e = embed_success("No-Roles Cleared", "All No-Roles restrictions have been removed.")
    e.add_field(name="Count", value=str(count))
    await message.reply(embed=e)

async def cmd_check(message: discord.Message, args: list[str]):
    guild = message.guild
    guild_id = str(guild.id)

    if not await is_mod(str(message.author.id), guild_id):
        return await message.reply(embed=embed_error("No Permission", "You don't have permission."))

    if not args:
        return await message.reply(embed=embed_error("Missing Argument", "Usage: `kcheck <@user|userId>`"))

    target_id = args[0].strip("<@!>").replace(">", "")

    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT * FROM no_roles WHERE user_id=? AND guild_id=? AND active=1",
            (target_id, guild_id)
        ) as cur:
            row = await cur.fetchone()

    if not row:
        return await message.reply(embed=embed_info("No-Roles Status", f"<@{target_id}> does not have an active No-Roles restriction."))

    rec = dict(zip(["user_id","guild_id","applied_by","applied_at","expires_at","reason","saved_roles","is_permanent","active"], row))
    applier_role = await get_bot_role(rec["applied_by"], guild_id)
    role_label = f"({applier_role.capitalize()})" if applier_role else ""
    expires_str = "Permanent" if rec["is_permanent"] else (ts_r(parse_iso(rec["expires_at"])) if rec["expires_at"] else "—")

    e = embed_info("No-Roles Status", f"<@{target_id}> currently has an active restriction.")
    e.add_field(name="👤 User", value=f"<@{target_id}>", inline=True)
    e.add_field(name="🛡️ Applied By", value=f"<@{rec['applied_by']}> {role_label}", inline=True)
    e.add_field(name="📅 Applied On", value=ts(parse_iso(rec["applied_at"])), inline=False)
    e.add_field(name="⏳ Expires In", value=expires_str, inline=True)
    e.add_field(name="📝 Reason", value=rec["reason"] or "—", inline=False)
    await message.reply(embed=e)

async def cmd_recover_check(message: discord.Message):
    guild = message.guild
    guild_id = str(guild.id)

    if not await is_mod(str(message.author.id), guild_id):
        return await message.reply(embed=embed_error("No Permission", "You don't have permission."))

    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT user_id, reason FROM no_roles WHERE guild_id=? AND active=1",
            (guild_id,)
        ) as cur:
            rows = await cur.fetchall()

    if not rows:
        return await message.reply(embed=embed_info("Recover", "No active No-Roles restrictions found."))

    users_list = "\n".join(f"<@{r[0]}> — {r[1] or 'No reason'}" for r in rows)
    e = embed_info("Recover Status", f"There are **{len(rows)}** active No-Roles restrictions.\nUse `krecover` to restore all their original roles.")
    e.add_field(name="Locked Users", value=users_list[:1024])
    await message.reply(embed=e)

async def cmd_krecover(message: discord.Message):
    guild = message.guild
    guild_id = str(guild.id)
    author_id = str(message.author.id)

    if not await is_mod(author_id, guild_id):
        return await message.reply(embed=embed_error("No Permission", "You don't have permission."))

    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT user_id FROM no_roles WHERE guild_id=? AND active=1",
            (guild_id,)
        ) as cur:
            rows = await cur.fetchall()

    if not rows:
        return await message.reply(embed=embed_info("Recover", "No active No-Roles restrictions to recover."))

    recovered = 0; failed = 0; missing = 0; already_admin = 0
    restored_map = {}

    for (uid,) in rows:
        try:
            member = await guild.fetch_member(int(uid))
            if member.guild_permissions.administrator:
                already_admin += 1
                continue
            result = await remove_no_roles(member, author_id, True)
            if result:
                recovered += 1
                restored_names = ", ".join(guild.get_role(int(r)).name for r in result["restored"] if guild.get_role(int(r))) or "none"
                restored_map[uid] = restored_names
        except discord.NotFound:
            missing += 1
        except Exception:
            failed += 1

    restored_text = "\n".join(f"<@{uid}>: {names}" for uid, names in restored_map.items()) or "—"

    e = embed_success("🔧 Recover Used", "The recover command was used.")
    e.add_field(name="🏠 Server", value=guild.name, inline=True)
    e.add_field(name="🛡️ Used By", value=message.author.mention, inline=True)
    e.add_field(name="📅 Used On", value=ts(datetime.now(timezone.utc)), inline=False)
    e.add_field(name="✅ Recovered", value=str(recovered), inline=True)
    e.add_field(name="🟨 Already Admin", value=str(already_admin), inline=True)
    e.add_field(name="❌ Failed", value=str(failed), inline=True)
    e.add_field(name="📦 Missing", value=str(missing), inline=True)
    e.add_field(name="⏳ Shared Cooldown", value="Started for 1 minute", inline=False)
    e.add_field(name="🟢 Restored Roles", value=restored_text[:1024], inline=False)
    await message.reply(embed=e)
    await send_log(guild, "recover", e)

# ─── BLACKLIST ────────────────────────────────────────────────────────────────

async def cmd_blacklist(message: discord.Message, args: list[str]):
    guild = message.guild
    author_id = str(message.author.id)
    guild_id = str(guild.id)

    if not await is_owner(author_id, guild_id):
        return await message.reply(embed=embed_error("No Permission", "Only bot owners can blacklist users."))

    if not args:
        return await message.reply(embed=embed_error("Missing Argument", "Usage: `kblacklist <@user|userId>`"))

    target_id = args[0].strip("<@!>").replace(">", "")
    try:
        target = await guild.fetch_member(int(target_id))
    except Exception:
        return await message.reply(embed=embed_error("User Not Found", "Could not find this user in the server."))

    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute("SELECT 1 FROM blacklist WHERE user_id=? AND guild_id=?", (target_id, guild_id)) as cur:
            exists = await cur.fetchone()

    if exists:
        return await message.reply(embed=embed_error("Already Blacklisted", f"{target.mention} is already blacklisted."))

    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT INTO blacklist (user_id, guild_id, added_by, added_at, username, added_by_username) VALUES (?,?,?,?,?,?)",
            (target_id, guild_id, author_id, now_iso(), target.name, message.author.name)
        )
        await db.commit()

    try:
        await target.ban(reason=f"Blacklisted by {message.author.name}")
    except Exception:
        return await message.reply(embed=embed_error("Ban Failed", "Added to blacklist but could not ban the user. Check bot permissions."))

    e = embed_success("Blacklisted", f"{target.name} has been blacklisted and banned.")
    e.add_field(name="👤 User", value=f"{target.name} ({target.mention})", inline=True)
    e.add_field(name="🛡️ Added By", value=f"{message.author.name} ({message.author.mention})", inline=True)
    e.add_field(name="📅 Added On", value=ts(datetime.now(timezone.utc)), inline=False)
    await message.reply(embed=e)
    await send_log(guild, "blacklist", e)

async def cmd_remove_blacklist(message: discord.Message, args: list[str]):
    guild = message.guild
    author_id = str(message.author.id)
    guild_id = str(guild.id)

    if not await is_owner(author_id, guild_id):
        return await message.reply(embed=embed_error("No Permission", "Only bot owners can remove users from the blacklist."))

    if not args:
        return await message.reply(embed=embed_error("Missing Argument", "Usage: `kremoveblacklist <@user|userId>`"))

    target_id = args[0].strip("<@!>").replace(">", "")

    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute("SELECT username FROM blacklist WHERE user_id=? AND guild_id=?", (target_id, guild_id)) as cur:
            row = await cur.fetchone()

    if not row:
        return await message.reply(embed=embed_error("Not Found", f"<@{target_id}> is not in the blacklist."))

    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("DELETE FROM blacklist WHERE user_id=? AND guild_id=?", (target_id, guild_id))
        await db.commit()

    try:
        await guild.unban(discord.Object(id=int(target_id)), reason=f"Removed from blacklist by {message.author.name}")
    except Exception:
        pass

    e = embed_success("Blacklist Removed", f"<@{target_id}> has been removed from the blacklist.")
    e.add_field(name="👤 User", value=f"<@{target_id}>", inline=True)
    e.add_field(name="🛡️ Removed By", value=message.author.name, inline=True)
    e.add_field(name="📅 Removed On", value=ts(datetime.now(timezone.utc)), inline=False)
    await message.reply(embed=e)
    await send_log(guild, "blacklist", e)

async def cmd_blacklist_list(message: discord.Message):
    guild = message.guild
    author_id = str(message.author.id)
    guild_id = str(guild.id)

    if not await is_owner(author_id, guild_id):
        return await message.reply(embed=embed_error("No Permission", "Only bot owners can view the blacklist."))

    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute("SELECT user_id, username, added_by_username, added_at FROM blacklist WHERE guild_id=?", (guild_id,)) as cur:
            rows = await cur.fetchall()

    if not rows:
        return await message.reply(embed=embed_info("⛔ Blacklist", "No users are blacklisted."))

    lines = [f"**#{i+1}** {r[1] or f'<@{r[0]}>'} — added by {r[2] or f'<@{r[3]}>'} on {ts(parse_iso(r[3]))}" for i, r in enumerate(rows)]
    e = embed_info("⛔ Blacklist", "\n".join(lines)[:4096])
    e.add_field(name="Total", value=str(len(rows)))
    await message.reply(embed=e)

# ─── ADMIN MANAGEMENT ────────────────────────────────────────────────────────

async def cmd_add_owner(message: discord.Message, args: list[str]):
    guild = message.guild
    author_id = str(message.author.id)
    guild_id = str(guild.id)

    if not await is_owner(author_id, guild_id):
        return await message.reply(embed=embed_error("No Permission", "Only bot owners can add other owners."))
    if not args:
        return await message.reply(embed=embed_error("Missing Argument", "Usage: `kaddowner <@user|userId>`"))

    target_id = args[0].strip("<@!>").replace(">", "")
    existing = await get_bot_role(target_id, guild_id)
    if existing == "owner":
        return await message.reply(embed=embed_error("Already Owner", f"<@{target_id}> is already a bot owner."))

    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT INTO bot_admins (user_id, guild_id, role, added_by, added_at) VALUES (?,?,?,?,?) ON CONFLICT(user_id,guild_id) DO UPDATE SET role='owner', added_by=excluded.added_by, added_at=excluded.added_at",
            (target_id, guild_id, "owner", author_id, now_iso())
        )
        await db.commit()

    e = embed_success("Owner Added", f"<@{target_id}> has been added as a bot owner.")
    e.add_field(name="👤 User", value=f"<@{target_id}>", inline=True)
    e.add_field(name="🛡️ Added By", value=message.author.mention, inline=True)
    await message.reply(embed=e)
    await send_log(guild, "noroles", e)

async def cmd_remove_owner(message: discord.Message, args: list[str]):
    guild = message.guild
    author_id = str(message.author.id)
    guild_id = str(guild.id)

    if not await is_owner(author_id, guild_id):
        return await message.reply(embed=embed_error("No Permission", "Only bot owners can remove other owners."))
    if not args:
        return await message.reply(embed=embed_error("Missing Argument", "Usage: `kremoveowner <@user|userId>`"))

    target_id = args[0].strip("<@!>").replace(">", "")
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("DELETE FROM bot_admins WHERE user_id=? AND guild_id=? AND role='owner'", (target_id, guild_id))
        await db.commit()

    e = embed_success("Owner Removed", f"<@{target_id}> has been removed as a bot owner.")
    await message.reply(embed=e)
    await send_log(guild, "noroles", e)

async def cmd_add_admin(message: discord.Message, args: list[str]):
    guild = message.guild
    author_id = str(message.author.id)
    guild_id = str(guild.id)

    if not await is_owner(author_id, guild_id):
        return await message.reply(embed=embed_error("No Permission", "Only bot owners can add admins."))
    if not args:
        return await message.reply(embed=embed_error("Missing Argument", "Usage: `kaddadmin <@user|userId>`"))

    target_id = args[0].strip("<@!>").replace(">", "")
    existing = await get_bot_role(target_id, guild_id)
    if existing == "owner":
        return await message.reply(embed=embed_error("Not Allowed", "Cannot add an owner as admin."))

    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT INTO bot_admins (user_id, guild_id, role, added_by, added_at) VALUES (?,?,?,?,?) ON CONFLICT(user_id,guild_id) DO UPDATE SET role='admin', added_by=excluded.added_by, added_at=excluded.added_at",
            (target_id, guild_id, "admin", author_id, now_iso())
        )
        await db.commit()

    e = embed_success("Admin Added", f"<@{target_id}> has been added as a bot admin.")
    e.add_field(name="👤 User", value=f"<@{target_id}>", inline=True)
    e.add_field(name="🛡️ Added By", value=message.author.mention, inline=True)
    await message.reply(embed=e)
    await send_log(guild, "noroles", e)

async def cmd_remove_admin(message: discord.Message, args: list[str]):
    guild = message.guild
    author_id = str(message.author.id)
    guild_id = str(guild.id)

    if not await is_owner(author_id, guild_id):
        return await message.reply(embed=embed_error("No Permission", "Only bot owners can remove admins."))
    if not args:
        return await message.reply(embed=embed_error("Missing Argument", "Usage: `kremoveadmin <@user|userId>`"))

    target_id = args[0].strip("<@!>").replace(">", "")
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("DELETE FROM bot_admins WHERE user_id=? AND guild_id=?", (target_id, guild_id))
        await db.commit()

    await message.reply(embed=embed_success("Admin Removed", f"<@{target_id}> has been removed as a bot admin."))

async def cmd_add_mod(message: discord.Message, args: list[str]):
    guild = message.guild
    author_id = str(message.author.id)
    guild_id = str(guild.id)

    if not await is_admin(author_id, guild_id):
        return await message.reply(embed=embed_error("No Permission", "Only bot owners/admins can add mods."))
    if not args:
        return await message.reply(embed=embed_error("Missing Argument", "Usage: `kaddmod <@user|userId>`"))

    target_id = args[0].strip("<@!>").replace(">", "")
    existing = await get_bot_role(target_id, guild_id)
    if existing in ("owner", "admin"):
        return await message.reply(embed=embed_error("Not Allowed", "Cannot add an owner/admin as mod."))

    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT INTO bot_admins (user_id, guild_id, role, added_by, added_at) VALUES (?,?,?,?,?) ON CONFLICT(user_id,guild_id) DO UPDATE SET role='mod', added_by=excluded.added_by, added_at=excluded.added_at",
            (target_id, guild_id, "mod", author_id, now_iso())
        )
        await db.commit()

    e = embed_success("Mod Added", f"<@{target_id}> can now use moderator commands.")
    e.add_field(name="👤 User", value=f"<@{target_id}>", inline=True)
    e.add_field(name="🛡️ Added By", value=message.author.mention, inline=True)
    await message.reply(embed=e)
    await send_log(guild, "noroles", e)

async def cmd_remove_mod(message: discord.Message, args: list[str]):
    guild = message.guild
    author_id = str(message.author.id)
    guild_id = str(guild.id)

    if not await is_admin(author_id, guild_id):
        return await message.reply(embed=embed_error("No Permission", "Only bot owners/admins can remove mods."))
    if not args:
        return await message.reply(embed=embed_error("Missing Argument", "Usage: `kremovemod <@user|userId>`"))

    target_id = args[0].strip("<@!>").replace(">", "")
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("DELETE FROM bot_admins WHERE user_id=? AND guild_id=? AND role='mod'", (target_id, guild_id))
        await db.commit()

    await message.reply(embed=embed_success("Mod Removed", f"<@{target_id}> has been removed as a bot mod."))

async def cmd_list(message: discord.Message, role: str):
    guild = message.guild
    author_id = str(message.author.id)
    guild_id = str(guild.id)

    if role == "owner" and not await is_owner(author_id, guild_id):
        return await message.reply(embed=embed_error("No Permission", "Only bot owners can view this list."))
    if role == "admin" and not await is_owner(author_id, guild_id):
        return await message.reply(embed=embed_error("No Permission", "Only bot owners can view this list."))
    if role == "mod" and not await is_admin(author_id, guild_id):
        return await message.reply(embed=embed_error("No Permission", "Only bot owners/admins can view this list."))

    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT user_id, added_by FROM bot_admins WHERE guild_id=? AND role=?",
            (guild_id, role)
        ) as cur:
            rows = await cur.fetchall()

    icons = {"owner": "👑", "admin": "🛡️", "mod": "👮"}
    title = f"{icons.get(role, '👤')} {role.capitalize()}s List"

    if not rows:
        return await message.reply(embed=embed_info(title, f"No {role}s registered."))

    per_page = 10
    page = rows[:per_page]
    lines = [f"**#{i+1}** <@{r[0]}> — added by <@{r[1]}>" for i, r in enumerate(page)]

    e = embed_info(title, "\n".join(lines))
    e.add_field(name=f"🏁 Total {role.capitalize()}s", value=str(len(rows)), inline=True)
    if len(rows) > per_page:
        e.add_field(name="📄 Page", value=f"1 / {(len(rows) // per_page) + 1}", inline=True)
    await message.reply(embed=e)

# ─── FRECOVER ────────────────────────────────────────────────────────────────

def embed_frecover_no_perm() -> discord.Embed:
    e = discord.Embed(
        title="ℹ️ No Permissions to Recover",
        description="No dangerous permissions have been removed by the protection system.\n\nAll roles already have their original permissions.",
        color=0x5865f2
    )
    e.timestamp = datetime.now(timezone.utc)
    return e


async def get_frecover_enabled(guild_id: str) -> bool:
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT enabled FROM frecover_settings WHERE guild_id=?",
            (guild_id,)
        ) as cur:
            row = await cur.fetchone()
    return bool(row and row[0] == 1)

async def get_frecover_roles(guild_id: str) -> list[str]:
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT role_id FROM frecover_roles WHERE guild_id=?",
            (guild_id,)
        ) as cur:
            rows = await cur.fetchall()
    return [r[0] for r in rows]

async def strip_all_permissions(role: discord.Role):
    try:
        await role.edit(permissions=discord.Permissions.none(), reason="frecover — stripped all permissions")
    except Exception:
        pass

async def cmd_frecover_toggle(message: discord.Message, args: list[str]):
    guild = message.guild
    author_id = str(message.author.id)
    guild_id = str(guild.id)

    if not await is_owner(author_id, guild_id):
        return await message.reply(embed=embed_frecover_no_perm())

    if not args or args[0].lower() not in ("on", "off"):
        return await message.reply(embed=embed_error("Invalid Argument", "Usage: `kfrecover on` or `kfrecover off`"))

    enabled = 1 if args[0].lower() == "on" else 0
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT INTO frecover_settings (guild_id, enabled) VALUES (?,?) ON CONFLICT(guild_id) DO UPDATE SET enabled=excluded.enabled",
            (guild_id, enabled)
        )
        await db.commit()

    status = "✅ Enabled" if enabled else "❌ Disabled"
    e = embed_success("Frecover Updated", f"Frecover protection is now **{status}**.")
    e.add_field(name="🛡️ Changed By", value=message.author.mention, inline=True)
    e.add_field(name="📅 Changed On", value=ts(datetime.now(timezone.utc)), inline=True)
    await message.reply(embed=e)

async def cmd_set_frecover(message: discord.Message, args: list[str]):
    guild = message.guild
    author_id = str(message.author.id)
    guild_id = str(guild.id)

    if not await is_owner(author_id, guild_id):
        return await message.reply(embed=embed_frecover_no_perm())

    if not args:
        return await message.reply(embed=embed_error("Missing Argument", "Usage: `ksetfrecover @role1 @role2 ...`"))

    added = []
    invalid = []

    for arg in args:
        role_id = arg.strip("<@&>").replace(">", "")
        try:
            role = guild.get_role(int(role_id))
            if not role:
                role = discord.utils.get(guild.roles, name=arg)
            if not role:
                invalid.append(arg)
                continue
        except ValueError:
            invalid.append(arg)
            continue

        async with aiosqlite.connect(DB_PATH) as db:
            await db.execute(
                "INSERT OR IGNORE INTO frecover_roles (guild_id, role_id, added_by, added_at) VALUES (?,?,?,?)",
                (guild_id, str(role.id), author_id, now_iso())
            )
            await db.commit()
        added.append(role.mention)

    desc = ""
    if added:
        desc += f"**Added roles:** {', '.join(added)}\n"
    if invalid:
        desc += f"**Not found:** {', '.join(invalid)}"

    e = embed_success("Frecover Roles Updated", desc.strip())
    e.add_field(name="ℹ️ Note", value="When frecover is ON and someone gets banned or kicked, ALL permissions will be stripped from these roles automatically.", inline=False)
    await message.reply(embed=e)

async def cmd_remove_frecover_role(message: discord.Message, args: list[str]):
    guild = message.guild
    author_id = str(message.author.id)
    guild_id = str(guild.id)

    if not await is_owner(author_id, guild_id):
        return await message.reply(embed=embed_frecover_no_perm())

    if not args:
        return await message.reply(embed=embed_error("Missing Argument", "Usage: `kremovefrecover @role`"))

    role_id = args[0].strip("<@&>").replace(">", "")
    try:
        role = guild.get_role(int(role_id))
    except ValueError:
        role = None

    if not role:
        return await message.reply(embed=embed_error("Invalid Role", "Could not find the specified role."))

    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "DELETE FROM frecover_roles WHERE guild_id=? AND role_id=?",
            (guild_id, str(role.id))
        )
        await db.commit()

    await message.reply(embed=embed_success("Frecover Role Removed", f"{role.mention} has been removed from the frecover list."))

async def cmd_frecover_list(message: discord.Message):
    guild = message.guild
    author_id = str(message.author.id)
    guild_id = str(guild.id)

    if not await is_owner(author_id, guild_id):
        return await message.reply(embed=embed_frecover_no_perm())

    role_ids = await get_frecover_roles(guild_id)
    enabled = await get_frecover_enabled(guild_id)
    status = "✅ Enabled" if enabled else "❌ Disabled"

    if not role_ids:
        e = embed_info("Frecover Roles", f"**Status:** {status}\n\nNo roles set. Use `ksetfrecover @role` to add roles.")
        return await message.reply(embed=e)

    lines = []
    for rid in role_ids:
        role = guild.get_role(int(rid))
        lines.append(role.mention if role else f"<deleted role {rid}>")

    e = embed_info("Frecover Roles", f"**Status:** {status}\n\n" + "\n".join(lines))
    e.add_field(name="Total Roles", value=str(len(role_ids)), inline=True)
    e.add_field(name="ℹ️ How it works", value="When frecover is ON, if anyone gets banned or kicked, ALL permissions will be stripped from the listed roles instantly.", inline=False)
    await message.reply(embed=e)

# ─── LOG CHANNELS ─────────────────────────────────────────────────────────────

async def cmd_set_log(message: discord.Message, log_type: str, args: list[str]):
    guild = message.guild
    author_id = str(message.author.id)
    guild_id = str(guild.id)

    if not await is_owner(author_id, guild_id):
        return await message.reply(embed=embed_error("No Permission", "Only bot owners can set log channels."))

    labels = {"blacklist": ("Blacklist", "bl"), "noroles": ("No-Roles", "no"), "recover": ("Recover", "re")}
    label, code = labels.get(log_type, ("", ""))

    if not args:
        return await message.reply(embed=embed_error("Missing Argument", f"Usage: `#log{code} <#channel|channelId>`"))

    channel_id = args[0].strip("<#>").replace(">", "")
    try:
        channel = guild.get_channel(int(channel_id))
        if not channel:
            channel = await guild.fetch_channel(int(channel_id))
    except Exception:
        return await message.reply(embed=embed_error("Invalid Channel", "Could not find the specified text channel."))

    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT INTO log_channels (guild_id, log_type, channel_id) VALUES (?,?,?) ON CONFLICT(guild_id, log_type) DO UPDATE SET channel_id=excluded.channel_id",
            (guild_id, log_type, str(channel.id))
        )
        await db.commit()

    e = embed_success(f"{label} Log Set", f"Log channel for **{label}** has been set to <#{channel.id}>.")
    await message.reply(embed=e)

# ─── HELP ────────────────────────────────────────────────────────────────────

async def cmd_help(message: discord.Message):
    guild = message.guild
    author_id = str(message.author.id)
    guild_id = str(guild.id)
    role = await get_bot_role(author_id, guild_id)

    e = discord.Embed(title="📋 Just Frame — Commands List", description="All available commands.", color=0x5865f2)
    e.set_footer(text=".gg/866")
    e.timestamp = datetime.now(timezone.utc)

    e.add_field(name="✏️ No-Roles", value="\n".join([
        "`kaddnoroles @user` — Apply No-Roles (choose duration + reason)",
        "`kremovenoroles @user` — Remove No-Roles from a user",
        "`kclearnoroles` — Remove No-Roles from all users *(Owners only)*",
        "`kcheck @user` — Check No-Roles status of a user",
        "`recover` — Check all active No-Roles restrictions",
        "`krecover` — Restore original roles for all No-Roles users",
    ]), inline=False)

    e.add_field(name="⛔ Blacklist", value="\n".join([
        "`kblacklist @user` — Blacklist + ban a user *(Owners only)*",
        "`kremoveblacklist @user` — Remove from blacklist + unban *(Owners only)*",
        "`kblacklistlist` — View all blacklisted users *(Owners only)*",
    ]), inline=False)

    e.add_field(name="👑 Bot Management", value="\n".join([
        "`kaddowner @user` — Add a bot owner *(Owners only)*",
        "`kremoveowner @user` — Remove a bot owner *(Owners only)*",
        "`kaddadmin @user` — Add a bot admin *(Owners only)*",
        "`kremoveadmin @user` — Remove a bot admin *(Owners only)*",
        "`kaddmod @user` — Add a bot mod *(Admins+)*",
        "`kremovemod @user` — Remove a bot mod *(Admins+)*",
        "`kownerlist` — List all bot owners",
        "`kadminlist` — List all bot admins",
        "`kmodlist` — List all bot mods",
    ]), inline=False)

    e.add_field(name="🔐 Frecover *(Owners only)*", value="\n".join([
        "`kfrecover on` — Enable frecover protection",
        "`kfrecover off` — Disable frecover protection",
        "`ksetfrecover @role1 @role2 ...` — Add roles to frecover list",
        "`kremovefrecover @role` — Remove a role from frecover list",
        "`kfrecoverlist` — View frecover status and protected roles",
    ]), inline=False)

    e.add_field(name="📢 Log Channels *(Owners only)*", value="\n".join([
        "`#logbl <#channel|id>` — Set blacklist log channel",
        "`#logno <#channel|id>` — Set No-Roles log channel",
        "`#logre <#channel|id>` — Set recover log channel",
        "`#logfr <#channel|id>` — Set frecover log channel",
    ]), inline=False)

    e.add_field(name="🔐 Permission Levels", value="\n".join([
        "👑 **Owner** — Full access to all commands",
        "🛡️ **Admin** — Can add/remove mods, use No-Roles commands",
        "👮 **Mod** — Can use No-Roles commands",
    ]), inline=False)

    if role:
        e.add_field(name="🎫 Your Role", value=f"You are a bot **{role.capitalize()}**.", inline=False)

    await message.reply(embed=e)

# ─── EVENTS ──────────────────────────────────────────────────────────────────

@bot.event
async def on_ready():
    print(f"✅ Just Frame is online as {bot.user} ({bot.user.id})")
    await bot.change_presence(activity=discord.Activity(type=discord.ActivityType.watching, name=".gg/866"))
    await init_db()
    for guild in bot.guilds:
        await ensure_server_owner_is_bot_owner(guild)
    print(f"📦 Serving {len(bot.guilds)} guild(s)")

@bot.event
async def on_guild_join(guild: discord.Guild):
    await ensure_server_owner_is_bot_owner(guild)

@bot.event
async def on_member_join(member: discord.Member):
    guild = member.guild
    guild_id = str(guild.id)
    user_id = str(member.id)

    if str(member.id) == str(guild.owner_id):
        await ensure_server_owner_is_bot_owner(guild)

    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute("SELECT 1 FROM blacklist WHERE user_id=? AND guild_id=?", (user_id, guild_id)) as cur:
            bl = await cur.fetchone()

    if bl:
        try:
            await member.ban(reason="User is blacklisted.")
        except Exception:
            pass
        return

    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute("SELECT 1 FROM no_roles WHERE user_id=? AND guild_id=? AND active=1", (user_id, guild_id)) as cur:
            nr = await cur.fetchone()

    if nr:
        no_roles_role = await ensure_role(guild, "No Roles")
        try:
            await member.add_roles(no_roles_role, reason="Re-applying No Roles on rejoin")
        except Exception:
            pass

@bot.event
async def on_member_ban(guild: discord.Guild, user: discord.User):
    guild_id = str(guild.id)
    if not await get_frecover_enabled(guild_id):
        return
    role_ids = await get_frecover_roles(guild_id)
    if not role_ids:
        return
    stripped = []
    for rid in role_ids:
        role = guild.get_role(int(rid))
        if role and role.permissions != discord.Permissions.none():
            await strip_all_permissions(role)
            stripped.append(role.name)
    if stripped:
        e = embed_info("🔐 Frecover Triggered (Ban)", f"A ban was detected. Permissions stripped from protected roles.")
        e.add_field(name="👤 Banned User", value=f"{user.mention} ({user.name})", inline=True)
        e.add_field(name="🛡️ Roles Stripped", value=", ".join(stripped), inline=False)
        e.timestamp = datetime.now(timezone.utc)
        await send_log(guild, "frecover", e)

@bot.event
async def on_member_remove(member: discord.Member):
    guild = member.guild
    guild_id = str(guild.id)
    if not await get_frecover_enabled(guild_id):
        return

    # تحقق إذا كان kick وليس leave عادي
    await asyncio.sleep(0.5)
    try:
        async for entry in guild.audit_logs(limit=5, action=discord.AuditLogAction.kick):
            if entry.target and entry.target.id == member.id:
                diff = (datetime.now(timezone.utc) - entry.created_at).total_seconds()
                if diff < 10:
                    role_ids = await get_frecover_roles(guild_id)
                    if not role_ids:
                        return
                    stripped = []
                    for rid in role_ids:
                        role = guild.get_role(int(rid))
                        if role and role.permissions != discord.Permissions.none():
                            await strip_all_permissions(role)
                            stripped.append(role.name)
                    if stripped:
                        e = embed_info("🔐 Frecover Triggered (Kick)", f"A kick was detected. Permissions stripped from protected roles.")
                        e.add_field(name="👤 Kicked User", value=f"{member.mention} ({member.name})", inline=True)
                        e.add_field(name="🛡️ By", value=f"{entry.user.mention}", inline=True)
                        e.add_field(name="🔒 Roles Stripped", value=", ".join(stripped), inline=False)
                        e.timestamp = datetime.now(timezone.utc)
                        await send_log(guild, "frecover", e)
                    return
    except Exception:
        pass

@bot.event
async def on_member_update(before: discord.Member, after: discord.Member):
    guild = after.guild
    guild_id = str(guild.id)
    user_id = str(after.id)

    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute("SELECT 1 FROM no_roles WHERE user_id=? AND guild_id=? AND active=1", (user_id, guild_id)) as cur:
            nr = await cur.fetchone()

    if not nr:
        return

    no_roles_role = discord.utils.get(guild.roles, name="No Roles")
    if not no_roles_role:
        return

    if no_roles_role in before.roles and no_roles_role not in after.roles:
        try:
            await after.add_roles(no_roles_role, reason="No Roles re-applied automatically")
            extra_roles = [r for r in after.roles if r != guild.default_role and r.name != "No Roles" and not r.managed]
            if extra_roles:
                await after.remove_roles(*extra_roles, reason="Keeping No Roles restriction")

            e = embed_info("No-Roles Re-applied", f"{after.mention} tried to remove the No-Roles role. It was re-applied automatically.")
            await send_log(guild, "noroles", e)
        except Exception:
            pass

@bot.event
async def on_message(message: discord.Message):
    if message.author.bot or not message.guild:
        return

    content = message.content.strip()
    lower = content.lower()
    parts = content.split()
    cmd = lower.split()[0] if lower.split() else ""
    args = parts[1:] if len(parts) > 1 else []

    try:
        if cmd == "kaddnoroles":
            await cmd_add_no_roles(message, args)
        elif cmd == "kremovenoroles":
            await cmd_remove_no_roles(message, args)
        elif cmd == "kclearnoroles":
            await cmd_clear_no_roles(message)
        elif cmd == "kcheck":
            await cmd_check(message, args)
        elif cmd == "recover":
            await cmd_recover_check(message)
        elif cmd == "krecover":
            await cmd_krecover(message)
        elif cmd == "kblacklist":
            await cmd_blacklist(message, args)
        elif cmd == "kremoveblacklist":
            await cmd_remove_blacklist(message, args)
        elif cmd == "kblacklistlist":
            await cmd_blacklist_list(message)
        elif cmd == "kaddowner":
            await cmd_add_owner(message, args)
        elif cmd == "kremoveowner":
            await cmd_remove_owner(message, args)
        elif cmd == "kaddadmin":
            await cmd_add_admin(message, args)
        elif cmd == "kremoveadmin":
            await cmd_remove_admin(message, args)
        elif cmd == "kaddmod":
            await cmd_add_mod(message, args)
        elif cmd == "kremovemod":
            await cmd_remove_mod(message, args)
        elif cmd == "kownerlist":
            await cmd_list(message, "owner")
        elif cmd == "kadminlist":
            await cmd_list(message, "admin")
        elif cmd == "kmodlist":
            await cmd_list(message, "mod")
        elif cmd == "#logbl":
            await cmd_set_log(message, "blacklist", args)
        elif cmd == "#logno":
            await cmd_set_log(message, "noroles", args)
        elif cmd == "#logre":
            await cmd_set_log(message, "recover", args)
        elif cmd == "#logfr":
            await cmd_set_log(message, "frecover", args)
        elif cmd == "kfrecover":
            await cmd_frecover_toggle(message, args)
        elif cmd == "ksetfrecover":
            await cmd_set_frecover(message, args)
        elif cmd == "kremovefrecover":
            await cmd_remove_frecover_role(message, args)
        elif cmd == "kfrecoverlist":
            await cmd_frecover_list(message)
        elif cmd == "khelp":
            await cmd_help(message)
    except Exception as e:
        print(f"Error handling command '{cmd}': {e}")
        try:
            await message.reply(embed=embed_error("Error", f"Something went wrong: {str(e)[:200]}"))
        except Exception:
            pass

# ─── RUN ─────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    if not TOKEN:
        raise ValueError("DISCORD_BOT_TOKEN is not set in environment variables.")
    bot.run(TOKEN)
