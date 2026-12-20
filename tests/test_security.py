"""Phase 6 安全基元单元测试：口令哈希与 HMAC 令牌。

纯离线测试：不加载模型、不访问网络、不依赖数据库。
"""
from app.core.security import create_token, decode_token, hash_password, verify_password

SECRET = b"x" * 32


def test_password_roundtrip():
    h = hash_password("s3cret-pw")
    assert h.startswith("pbkdf2$")
    assert verify_password("s3cret-pw", h)
    assert not verify_password("wrong-pw", h)


def test_password_hash_is_salted():
    # 同一口令两次哈希结果必须不同（随机盐）
    assert hash_password("same-password") != hash_password("same-password")


def test_verify_malformed_hash_returns_false():
    # 格式非法的哈希必须返回 False，而不是抛异常
    assert verify_password("x", "not-a-hash") is False
    assert verify_password("x", "") is False


def test_token_roundtrip():
    token = create_token(SECRET, "admin", "admin", ttl_hours=1)
    payload = decode_token(SECRET, token)
    assert payload is not None
    assert payload.sub == "admin"
    assert payload.role == "admin"
    assert payload.exp > 0


def test_token_tamper_and_wrong_secret():
    token = create_token(SECRET, "admin", "admin")
    # 篡改签名尾部
    assert decode_token(SECRET, token[:-2] + "xx") is None
    # 服务器密钥不同
    assert decode_token(b"other-secret", token) is None
    # 完全非法的输入
    assert decode_token(SECRET, "garbage") is None


def test_token_expiry():
    # 负 TTL => 已过期
    token = create_token(SECRET, "admin", "admin", ttl_hours=-1)
    assert decode_token(SECRET, token) is None
