# bot3.py
# Moderation + Auto Replies + Filter + 3 Warn = Mute 24h + Second = Ban
# Temp Voice + Dashboard + /اعلان + /اعلان_امبد
# discord.py 2.x

import os
import re
import json
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import discord
from discord.ext import commands, tasks
from discord import app_commands

TOKEN = os.getenv("TOKEN", "")

# =========================
# IDs
# =========================
ADMIN_ROLE_ID = 1471958610526343188
PUNISH_CHANNEL_ID = 1472845204666056774
CREATE_VOICE_CHANNEL_ID = 1442900051243307170

# =========================
# STYLE
# =========================
EMBED_COLOR = 0xF1C95E
EMOJI_OK = str(discord.PartialEmoji(name="e", id=1458212400678440992))
EMOJI_BACK = str(discord.PartialEmoji(name="e", id=1458216812755030261))

# =========================
# AUTO REPLIES
# =========================
AUTO_REPLIES = [
    ({"brb", "برب"}, f"تروح وترجع بالسلامة، موفق/ه {EMOJI_OK}"),
    ({"السلام عليكم", "السلام عليكم ورحمة الله وبركاته", "سلام"}, f"وعليكم السلام ورحمة الله وبركاته {EMOJI_OK}"),
    ({"باك", "back"}, f"ولكم باك {EMOJI_BACK}"),
]

# =========================
# BANNED WORDS
# =========================
BANNED_WORDS = [
    "كس امك","قحبة","فقحتك","حمار","حيوان","كس ابوك","نيك","نيقا",
    "يخرب بيتك","زب","زق","بول","سمبول","يلعنك","fuck","fuck you","كلب"
]

# =========================
# STATE (persist)
# =========================
STATE_FILE = "mod_state.json"

def utcnow():
    return datetime.now(timezone.utc)

def norm(s: str) -> str:
    s = s.lower().strip()
    s = re.sub(r"\s+", " ", s)
    return s

def contains_bad(s: str) -> bool:
    t = norm(s)
    return any(w in t for w in BANNED_WORDS)

def load_state():
    if not os.path.exists(STATE_FILE):
        return {"warn": {}, "had_mute": [], "muted_until": {}}
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {"warn": {}, "had_mute": [], "muted_until": {}}

def save_state(st):
    try:
        with open(STATE_FILE, "w", encoding="utf-8") as f:
            json.dump(st, f, ensure_ascii=False)
    except Exception:
        pass

st = load_state()
warn_count = {int(k): int(v) for k, v in st.get("warn", {}).items()}
had_mute_before = set(int(x) for x in st.get("had_mute", []))
muted_until = {}
for k, v in st.get("muted_until", {}).items():
    try:
        muted_until[int(k)] = datetime.fromisoformat(v)
    except Exception:
        pass

# =========================
# BOT SETUP
# =========================
intents = discord.Intents.default()
intents.members = True
intents.message_content = True
intents.voice_states = True

bot = commands.Bot(command_prefix="!", intents=intents)

# =========================
# MUTED ROLE
# =========================
async def ensure_muted_role(guild: discord.Guild) -> discord.Role:
    role = discord.utils.get(guild.roles, name="Muted")
    if role:
        return role
    return await guild.create_role(name="Muted", reason="Auto-created muted role")

async def apply_muted_permissions(guild: discord.Guild, muted_role: discord.Role):
    punish = guild.get_channel(PUNISH_CHANNEL_ID)
    for ch in guild.channels:
        try:
            if punish and ch.id == punish.id:
                await ch.set_permissions(muted_role, view_channel=True, send_messages=True, read_message_history=True, connect=False, speak=False)
            else:
                await ch.set_permissions(muted_role, view_channel=False, send_messages=False, read_message_history=False, connect=False, speak=False)
        except discord.Forbidden:
            continue

async def mute_24h(member: discord.Member):
    role = await ensure_muted_role(member.guild)
    await apply_muted_permissions(member.guild, role)
    try:
        await member.add_roles(role, reason="3 violations -> mute 24h")
    except discord.Forbidden:
        return
    muted_until[member.id] = utcnow() + timedelta(hours=24)

    st["muted_until"] = {str(k): v.isoformat() for k, v in muted_until.items()}
    save_state(st)

    punish = member.guild.get_channel(PUNISH_CHANNEL_ID)
    if isinstance(punish, discord.TextChannel):
        await punish.send(f"{role.mention}\n**أنت مبند بسبب خرقك للقوانين**")

async def unmute_if_expired(guild: discord.Guild, user_id: int):
    member = guild.get_member(user_id)
    if not member:
        return
    role = discord.utils.get(guild.roles, name="Muted")
    if role and role in member.roles:
        try:
            await member.remove_roles(role, reason="Mute expired")
        except discord.Forbidden:
            pass

@tasks.loop(seconds=30)
async def mute_watcher():
    now = utcnow()
    expired = [uid for uid, until in muted_until.items() if now >= until]
    if not expired:
        return

    for uid in expired:
        for g in bot.guilds:
            await unmute_if_expired(g, uid)
        muted_until.pop(uid, None)
        warn_count.pop(uid, None)
        had_mute_before.add(uid)

    st["warn"] = {str(k): v for k, v in warn_count.items()}
    st["had_mute"] = list(had_mute_before)
    st["muted_until"] = {str(k): v.isoformat() for k, v in muted_until.items()}
    save_state(st)

# =========================
# TEMP VOICE + DASHBOARD
# =========================
@dataclass
class TempRoom:
    voice_id: int
    text_id: int
    owner_id: int

temp_rooms: dict[int, TempRoom] = {}

def is_admin(member: discord.Member) -> bool:
    return any(r.id == ADMIN_ROLE_ID for r in member.roles)

def is_owner(voice_id: int, user_id: int) -> bool:
    tr = temp_rooms.get(voice_id)
    return bool(tr and tr.owner_id == user_id)

class VoiceDash(discord.ui.View):
    def __init__(self, voice_id: int):
        super().__init__(timeout=None)
        self.voice_id = voice_id

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            return False
        if not is_owner(self.voice_id, interaction.user.id):
            await interaction.response.send_message("هذا الداشبورد خاص بصاحب الروم.", ephemeral=True)
            return False
        return True

    def vch(self, guild: discord.Guild):
        ch = guild.get_channel(self.voice_id)
        return ch if isinstance(ch, discord.VoiceChannel) else None

    # Row 0
    @discord.ui.button(label="تغيير اسم", style=discord.ButtonStyle.secondary, row=0)
    async def rename(self, interaction: discord.Interaction, _):
        await interaction.response.send_modal(RenameModal(self.voice_id))

    @discord.ui.button(label="عدد الأعضاء", style=discord.ButtonStyle.secondary, row=0)
    async def limit(self, interaction: discord.Interaction, _):
        await interaction.response.send_modal(LimitModal(self.voice_id))

    @discord.ui.button(label="الخصوصية", style=discord.ButtonStyle.secondary, row=0)
    async def privacy(self, interaction: discord.Interaction, _):
        v = self.vch(interaction.guild)
        if not v:
            return await interaction.response.send_message("الروم غير موجود.", ephemeral=True)
        base = interaction.guild.default_role
        ow = v.overwrites_for(base)
        cur = ow.connect if ow.connect is not None else True
        ow.connect = not cur
        await v.set_permissions(base, overwrite=ow)
        await interaction.response.send_message("✅ تم تغيير الخصوصية.", ephemeral=True)

    @discord.ui.button(label="الثقة", style=discord.ButtonStyle.success, row=0)
    async def trust(self, interaction: discord.Interaction, _):
        await interaction.response.send_modal(MemberPermModal(self.voice_id, mode="trust"))

    @discord.ui.button(label="عدم الثقة", style=discord.ButtonStyle.danger, row=0)
    async def untrust(self, interaction: discord.Interaction, _):
        await interaction.response.send_modal(MemberPermModal(self.voice_id, mode="untrust"))

    # Row 1
    @discord.ui.button(label="دعوة", style=discord.ButtonStyle.secondary, row=1)
    async def invite(self, interaction: discord.Interaction, _):
        v = self.vch(interaction.guild)
        if not v:
            return await interaction.response.send_message("الروم غير موجود.", ephemeral=True)
        inv = await v.create_invite(max_uses=1, unique=True)
        await interaction.response.send_message(inv.url, ephemeral=True)

    @discord.ui.button(label="طرد", style=discord.ButtonStyle.secondary, row=1)
    async def kick(self, interaction: discord.Interaction, _):
        await interaction.response.send_modal(KickModal(self.voice_id))

    @discord.ui.button(label="تغيير منطقة", style=discord.ButtonStyle.secondary, row=1)
    async def region(self, interaction: discord.Interaction, _):
        await interaction.response.send_modal(RegionModal(self.voice_id))

    @discord.ui.button(label="حظر", style=discord.ButtonStyle.danger, row=1)
    async def ban(self, interaction: discord.Interaction, _):
        await interaction.response.send_modal(MemberPermModal(self.voice_id, mode="ban"))

    @discord.ui.button(label="رفع الحظر", style=discord.ButtonStyle.success, row=1)
    async def unban(self, interaction: discord.Interaction, _):
        await interaction.response.send_modal(MemberPermModal(self.voice_id, mode="unban"))

    # Row 2
    @discord.ui.button(label="أخذ الملكية", style=discord.ButtonStyle.secondary, row=2)
    async def take(self, interaction: discord.Interaction, _):
        tr = temp_rooms.get(self.voice_id)
        if tr:
            tr.owner_id = interaction.user.id
        await interaction.response.send_message("👑 أنت الآن صاحب الروم.", ephemeral=True)

    @discord.ui.button(label="نقل ملكية", style=discord.ButtonStyle.secondary, row=2)
    async def transfer(self, interaction: discord.Interaction, _):
        await interaction.response.send_modal(TransferModal(self.voice_id))

    @discord.ui.button(label="إلغاء", style=discord.ButtonStyle.danger, row=2)
    async def delete(self, interaction: discord.Interaction, _):
        await interaction.response.send_message("🗑️ تم حذف الروم.", ephemeral=True)
        await delete_temp_room(interaction.guild, self.voice_id)

class RenameModal(discord.ui.Modal, title="تغيير اسم الروم"):
    new_name = discord.ui.TextInput(label="الاسم الجديد", max_length=100)
    def __init__(self, voice_id: int):
        super().__init__()
        self.voice_id = voice_id
    async def on_submit(self, interaction: discord.Interaction):
        v = interaction.guild.get_channel(self.voice_id)
        if not isinstance(v, discord.VoiceChannel):
            return await interaction.response.send_message("الروم غير موجود.", ephemeral=True)
        await v.edit(name=self.new_name.value)
        await interaction.response.send_message("✅ تم.", ephemeral=True)

class LimitModal(discord.ui.Modal, title="تحديد عدد الأعضاء"):
    limit = discord.ui.TextInput(label="العدد", placeholder="مثال: 5")
    def __init__(self, voice_id: int):
        super().__init__()
        self.voice_id = voice_id
    async def on_submit(self, interaction: discord.Interaction):
        v = interaction.guild.get_channel(self.voice_id)
        if not isinstance(v, discord.VoiceChannel):
            return await interaction.response.send_message("الروم غير موجود.", ephemeral=True)
        try:
            n = int(self.limit.value)
        except ValueError:
            return await interaction.response.send_message("رقم غير صحيح.", ephemeral=True)
        await v.edit(user_limit=n)
        await interaction.response.send_message("✅ تم.", ephemeral=True)

class RegionModal(discord.ui.Modal, title="تغيير منطقة الروم"):
    region = discord.ui.TextInput(label="المنطقة", placeholder="auto / europe / us-central ...")
    def __init__(self, voice_id: int):
        super().__init__()
        self.voice_id = voice_id
    async def on_submit(self, interaction: discord.Interaction):
        v = interaction.guild.get_channel(self.voice_id)
        if not isinstance(v, discord.VoiceChannel):
            return await interaction.response.send_message("الروم غير موجود.", ephemeral=True)
        val = norm(self.region.value)
        await v.edit(rtc_region=None if val in {"auto","automatic","none"} else val)
        await interaction.response.send_message("✅ تم.", ephemeral=True)

class MemberPermModal(discord.ui.Modal, title="إعدادات عضو"):
    user_id = discord.ui.TextInput(label="ID العضو")
    def __init__(self, voice_id: int, mode: str):
        super().__init__()
        self.voice_id = voice_id
        self.mode = mode
    async def on_submit(self, interaction: discord.Interaction):
        v = interaction.guild.get_channel(self.voice_id)
        if not isinstance(v, discord.VoiceChannel):
            return await interaction.response.send_message("الروم غير موجود.", ephemeral=True)
        try:
            uid = int(self.user_id.value.strip())
        except ValueError:
            return await interaction.response.send_message("ID غير صحيح.", ephemeral=True)

        member = interaction.guild.get_member(uid)
        if not member:
            return await interaction.response.send_message("العضو غير موجود.", ephemeral=True)

        ow = v.overwrites_for(member)

        if self.mode == "trust":
            ow.view_channel = True
            ow.connect = True
        elif self.mode == "untrust":
            ow.view_channel = None
            ow.connect = None
        elif self.mode == "ban":
            ow.view_channel = True
            ow.connect = False
            if member.voice and member.voice.channel and member.voice.channel.id == v.id:
                try:
                    await member.move_to(None)
                except discord.Forbidden:
                    pass
        elif self.mode == "unban":
            ow.view_channel = None
            ow.connect = None

        await v.set_permissions(member, overwrite=ow)
        await interaction.response.send_message("✅ تم.", ephemeral=True)

class KickModal(discord.ui.Modal, title="طرد عضو من الروم"):
    user_id = discord.ui.TextInput(label="ID العضو")
    def __init__(self, voice_id: int):
        super().__init__()
        self.voice_id = voice_id
    async def on_submit(self, interaction: discord.Interaction):
        v = interaction.guild.get_channel(self.voice_id)
        if not isinstance(v, discord.VoiceChannel):
            return await interaction.response.send_message("الروم غير موجود.", ephemeral=True)
        try:
            uid = int(self.user_id.value.strip())
        except ValueError:
            return await interaction.response.send_message("ID غير صحيح.", ephemeral=True)
        member = interaction.guild.get_member(uid)
        if not member or not member.voice or not member.voice.channel or member.voice.channel.id != v.id:
            return await interaction.response.send_message("العضو غير موجود بالروم.", ephemeral=True)
        await member.move_to(None)
        await interaction.response.send_message("✅ تم طرده.", ephemeral=True)

class TransferModal(discord.ui.Modal, title="نقل ملكية الروم"):
    user_id = discord.ui.TextInput(label="ID العضو الجديد")
    def __init__(self, voice_id: int):
        super().__init__()
        self.voice_id = voice_id
    async def on_submit(self, interaction: discord.Interaction):
        try:
            uid = int(self.user_id.value.strip())
        except ValueError:
            return await interaction.response.send_message("ID غير صحيح.", ephemeral=True)
        member = interaction.guild.get_member(uid)
        if not member:
            return await interaction.response.send_message("العضو غير موجود.", ephemeral=True)
        tr = temp_rooms.get(self.voice_id)
        if tr:
            tr.owner_id = uid
        await interaction.response.send_message("✅ تم نقل الملكية.", ephemeral=True)

async def create_temp_room(member: discord.Member, create_vc: discord.VoiceChannel) -> TempRoom:
    guild = member.guild
    category = create_vc.category

    overwrites_voice = {
        guild.default_role: discord.PermissionOverwrite(view_channel=True, connect=True),
        member: discord.PermissionOverwrite(view_channel=True, connect=True, speak=True, manage_channels=True, move_members=True),
    }
    voice = await guild.create_voice_channel(
        name=f"Room | {member.display_name}",
        category=category,
        overwrites=overwrites_voice,
        reason="Temp voice created",
    )

    overwrites_text = {
        guild.default_role: discord.PermissionOverwrite(view_channel=False),
        member: discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True),
    }
    text = await guild.create_text_channel(
        name=f"room-control-{member.display_name}".lower().replace(" ", "-"),
        category=category,
        overwrites=overwrites_text,
        reason="Temp control channel",
    )

    try:
        await member.move_to(voice)
    except discord.Forbidden:
        pass

    tr = TempRoom(voice_id=voice.id, text_id=text.id, owner_id=member.id)
    temp_rooms[voice.id] = tr

    embed = discord.Embed(title="🎛️ داشبورد الروم المؤقت", description="استخدم الأزرار للتحكم.", color=EMBED_COLOR)
    await text.send(embed=embed, view=VoiceDash(voice.id))
    return tr

async def delete_temp_room(guild: discord.Guild, voice_id: int):
    tr = temp_rooms.get(voice_id)
    if not tr:
        return
    v = guild.get_channel(tr.voice_id)
    t = guild.get_channel(tr.text_id)
    if isinstance(v, discord.VoiceChannel):
        try:
            await v.delete()
        except discord.Forbidden:
            pass
    if isinstance(t, discord.TextChannel):
        try:
            await t.delete()
        except discord.Forbidden:
            pass
    temp_rooms.pop(voice_id, None)

# =========================
# ANNOUNCE SLASH COMMANDS
# =========================
def require_admin(interaction: discord.Interaction) -> bool:
    if not isinstance(interaction.user, discord.Member):
        return False
    return is_admin(interaction.user)

@bot.tree.command(name="اعلان", description="إعلان رسالة طويلة في الخاص للكل (للإدارة فقط)")
@app_commands.describe(النص="نص الإعلان")
async def اعلان(interaction: discord.Interaction, النص: str):
    if not require_admin(interaction):
        return await interaction.response.send_message("هذا الأمر للإدارة فقط.", ephemeral=True)

    await interaction.response.send_message("⏳ جاري إرسال الإعلان في الخاص...", ephemeral=True)

    ok = 0
    fail = 0
    for m in interaction.guild.members:
        if m.bot:
            continue
        try:
            await m.send(نص)
            ok += 1
        except discord.Forbidden:
            fail += 1

    await interaction.followup.send(f"✅ تم الإرسال: {ok}\n❌ فشل الإرسال: {fail}", ephemeral=True)

@bot.tree.command(name="اعلان_امبد", description="إعلان إمبد في الخاص للكل (للإدارة فقط)")
@app_commands.describe(العنوان="عنوان الإعلان", النص="محتوى الإعلان")
async def اعلان_امبد(interaction: discord.Interaction, العنوان: str, النص: str):
    if not require_admin(interaction):
        return await interaction.response.send_message("هذا الأمر للإدارة فقط.", ephemeral=True)

    await interaction.response.send_message("⏳ جاري إرسال الإعلان (إمبد)...", ephemeral=True)

    e = discord.Embed(title=العنوان, description=النص, color=EMBED_COLOR)

    ok = 0
    fail = 0
    for m in interaction.guild.members:
        if m.bot:
            continue
        try:
            await m.send(embed=e)
            ok += 1
        except discord.Forbidden:
            fail += 1

    await interaction.followup.send(f"✅ تم الإرسال: {ok}\n❌ فشل الإرسال: {fail}", ephemeral=True)

# =========================
# EVENTS
# =========================
@bot.event
async def on_ready():
    print(f"[BOT3] Logged in as {bot.user}")
    if not mute_watcher.is_running():
        mute_watcher.start()
    try:
        await bot.tree.sync()
    except Exception:
        pass

@bot.event
async def on_message(message: discord.Message):
    if message.author.bot:
        return

    txt = norm(message.content)

    # Auto replies
    for keys, reply in AUTO_REPLIES:
        if txt in {norm(k) for k in keys}:
            try:
                await message.reply(reply, mention_author=False)
            except discord.Forbidden:
                pass
            break

    # Filter bad words
    if contains_bad(message.content):
        try:
            await message.delete()
        except discord.Forbidden:
            pass

        uid = message.author.id

        # Second time after mute -> Ban
        if uid in had_mute_before and isinstance(message.author, discord.Member):
            try:
                await message.author.send("لقد تم تبنيدك بسبب خرق القوانين للمره الثانية")
            except discord.Forbidden:
                pass
            try:
                await message.author.ban(reason="Second offense after mute")
            except discord.Forbidden:
                pass
            return

        warn_count[uid] = warn_count.get(uid, 0) + 1
        st["warn"] = {str(k): v for k, v in warn_count.items()}
        save_state(st)

        try:
            await message.author.send("⚠️ تم حذف رسالتك لاحتوائها على كلمات مخالفة للقوانين. الرجاء الالتزام.")
        except discord.Forbidden:
            pass

        if warn_count[uid] >= 3 and isinstance(message.author, discord.Member):
            await mute_24h(message.author)

        return

    await bot.process_commands(message)

@bot.event
async def on_voice_state_update(member: discord.Member, before: discord.VoiceState, after: discord.VoiceState):
    # Enter create channel
    if after.channel and after.channel.id == CREATE_VOICE_CHANNEL_ID and isinstance(after.channel, discord.VoiceChannel):
        await create_temp_room(member, after.channel)
        return

    # Delete when empty
    if before.channel and isinstance(before.channel, discord.VoiceChannel):
        if before.channel.id in temp_rooms and len(before.channel.members) == 0:
            await delete_temp_room(member.guild, before.channel.id)

# =========================
# RUN
# =========================
if not TOKEN:
    raise RuntimeError("حط TOKEN في Railway Variables باسم TOKEN.")
bot.run(TOKEN)
