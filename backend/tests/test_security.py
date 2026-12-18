from app.security import hash_password, verify_password


def test_hash_round_trip_and_salting() -> None:
    a = hash_password("selam-owner-demo")
    b = hash_password("selam-owner-demo")
    assert a != b  # random salt
    assert a.startswith("scrypt$")
    assert verify_password("selam-owner-demo", a)
    assert verify_password("selam-owner-demo", b)
    assert not verify_password("selam-owner-dem0", a)


def test_malformed_or_foreign_hashes_are_rejected() -> None:
    assert not verify_password("x", "")
    assert not verify_password("x", "bcrypt$1$2$3$aa$bb")
    assert not verify_password("x", "not-a-hash")
