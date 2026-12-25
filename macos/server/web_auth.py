# -*- coding: utf-8 -*-
"""网页端访问控制：给「从公网进来的请求」加一道密码。

安全模型（为什么这样设计）：
  - 局域网直连（家里电脑/手机连同一个 WiFi）→ **免密**，行为和以前完全一样
  - 经过内网穿透隧道进来的请求 → **必须输密码**
  - Tailscale 之类的点对点私网网段 → 免密（本身就是加密私网）

判定依据是请求头里有没有 Cloudflare 注入的 CF-* 头：
cloudflared 转发时一定会加上 CF-Connecting-IP / CF-Ray，
访客无法去掉，所以「隧道来的请求必然被判为外部」；
反过来，局域网访客即使伪造这些头，也只会被判成外部而要求密码
—— 误判方向是「更严格」，不会漏放。**这个方向性是本方案成立的关键。**

密码和签名密钥存在共享设置里（SQLite），托盘程序与网页端同源。
"""

import hashlib
import hmac
import ipaddress
import secrets
import threading
import time

COOKIE_NAME = "sub_access"
COOKIE_TTL = 60 * 60 * 24 * 30          # 令牌 30 天，手机不用天天输

# 密码字符集：去掉 0/O/1/l/I 这些看错就输错的字符
ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"

# 触发「来源是外部」的请求头（小写比较）
CF_HEADERS = ("cf-connecting-ip", "cf-ray", "cf-visitor", "cf-ipcountry")

_PRIVATE_NETS = [ipaddress.ip_network(n) for n in (
    "127.0.0.0/8",        # 本机
    "10.0.0.0/8",         # 局域网 A
    "172.16.0.0/12",      # 局域网 B
    "192.168.0.0/16",     # 局域网 C
    "169.254.0.0/16",     # link-local
    "100.64.0.0/10",      # Tailscale / CGNAT
    "::1/128",
    "fc00::/7",
    "fe80::/10",
)]

# 连续输错多少次锁多久（防暴力破解）
MAX_FAILS = 5
LOCK_SECONDS = 300
# 失败计数的滑动窗口：距上次失败超过这么久，计数清零重新数
FAIL_WINDOW = 600

# ip -> (连续失败次数, 锁定截止时间戳, 上次失败时间戳)
_FAILS = {}
_FAIL_LOCK = threading.Lock()


# ---------------------------------------------------------------- 密码与密钥

def gen_password(groups=3, size=4):
    """生成形如 abcd-efgh-jkmn 的密码：好念、手机上好输，熵约 60 位。"""
    parts = []
    for _ in range(groups):
        parts.append("".join(secrets.choice(ALPHABET) for _ in range(size)))
    return "-".join(parts)


def ensure_credentials(settings, save_settings=None):
    """确保设置里有 password / secret，没有就生成。返回 (password, secret)。"""
    changed = False
    pw = settings.get("access_password")
    if not pw or not isinstance(pw, str):
        pw = gen_password()
        settings["access_password"] = pw
        changed = True
    sk = settings.get("access_secret")
    if not sk or not isinstance(sk, str):
        sk = secrets.token_hex(32)
        settings["access_secret"] = sk
        changed = True
    if changed and save_settings:
        try:
            save_settings(settings)
        except Exception:
            pass
    return pw, sk


def rotate_password(settings, save_settings=None):
    """换一个新密码（旧 cookie 会自动失效，因为签名里含密码）。"""
    settings["access_password"] = gen_password()
    settings["access_secret"] = secrets.token_hex(32)
    if save_settings:
        try:
            save_settings(settings)
        except Exception:
            pass
    return settings["access_password"]


def token_for(password, secret):
    """登录令牌 = HMAC(secret, password)。

    把密码本身卷进签名，改密码后旧令牌立刻作废，不用维护会话表。
    """
    return hmac.new(secret.encode("utf-8"),
                    ("sub-access|" + password).encode("utf-8"),
                    hashlib.sha256).hexdigest()


def check_password(given, real):
    if not given or not real:
        return False
    return hmac.compare_digest(str(given).strip(), str(real))


def check_token(value, password, secret):
    if not value:
        return False
    return hmac.compare_digest(str(value), token_for(password, secret))


# ---------------------------------------------------------------- 来源判定

def ip_is_private(ip):
    if not ip:
        return False
    try:
        addr = ipaddress.ip_address(ip.strip())
    except Exception:
        return False
    for net in _PRIVATE_NETS:
        try:
            if addr.version == net.version and addr in net:
                return True
        except Exception:
            continue
    return False


def looks_external(headers, remote_addr):
    """headers: 小写键的 dict。True = 需要密码。"""
    for h in CF_HEADERS:
        try:
            if headers.get(h):
                return True
        except Exception:
            continue
    if ip_is_private(remote_addr):
        return False
    # 127.0.0.1 之外的、又不像私网的地址（例如公网直连）也算外部
    return True


# ---------------------------------------------------------------- 失败限速

def locked_for(ip):
    """返回剩余锁定秒数（0 = 没锁）。

    注意：**只有「真的处于锁定期」才清记录**。早先的写法是
    「now > until 就清」，而未达阈值时 until 一直是 0，
    于是每查一次就把失败计数抹掉 —— 连续点 100 次错误密码也永远锁不上（踩过的坑）。
    """
    with _FAIL_LOCK:
        rec = _FAILS.get(ip)
        if not rec:
            return 0
        count, until, last = rec
        now = time.time()
        if until:
            if now < until:
                return max(1, int(until - now))
            _FAILS.pop(ip, None)          # 封锁期已过 → 解锁并重置
            return 0
        if last and now - last > FAIL_WINDOW:
            _FAILS.pop(ip, None)          # 失败太久远，不再累计
            return 0
        return 0


def note_fail(ip):
    """记一次失败。返回「还能错几次」（0 = 本次已触发锁定）。"""
    with _FAIL_LOCK:
        now = time.time()
        count, until, last = _FAILS.get(ip, (0, 0, 0))
        if (until and now >= until) or (last and now - last > FAIL_WINDOW):
            count, until = 0, 0           # 上一轮已过期，重新计数
        count += 1
        if count >= MAX_FAILS:
            until = now + LOCK_SECONDS
        _FAILS[ip] = (count, until, now)
        return max(0, MAX_FAILS - count)


def note_ok(ip):
    with _FAIL_LOCK:
        _FAILS.pop(ip, None)


def reset_fails():
    with _FAIL_LOCK:
        _FAILS.clear()
