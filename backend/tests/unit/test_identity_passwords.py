"""密码派生使用随机盐，且拒绝伪造成本参数或损坏摘要。"""

from platform_services.identity.passwords import hash_password, verify_password


def test_password_hash_has_random_salt_and_verifies_only_correct_password() -> None:
    first = hash_password("long-test-password")
    second = hash_password("long-test-password")
    assert first != second
    assert "long-test-password" not in first
    assert verify_password("long-test-password", first)
    assert not verify_password("another-password", first)
    assert not verify_password("long-test-password", first.replace("16384", "1048576"))
    assert not verify_password("long-test-password", "corrupt")
