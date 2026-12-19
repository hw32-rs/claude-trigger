from github_webhook_relay.signature import compute_signature, verify_signature

SECRET = b"It's a Secret to Everybody"
BODY = b"Hello, World!"


def test_github_documented_example():
    # GitHub ドキュメントの検証用サンプル値
    expected = "sha256=757107ea0eb2509fc211221cce984b8a37570b6d7586c22c46f4379c8b043e17"
    assert compute_signature(SECRET, BODY) == expected
    assert verify_signature(SECRET, BODY, expected)


def test_rejects_wrong_signature():
    assert not verify_signature(SECRET, BODY, "sha256=" + "0" * 64)


def test_rejects_modified_body():
    sig = compute_signature(SECRET, BODY)
    assert not verify_signature(SECRET, BODY + b"!", sig)


def test_rejects_wrong_secret():
    sig = compute_signature(b"other", BODY)
    assert not verify_signature(SECRET, BODY, sig)


def test_rejects_missing_or_malformed_header():
    assert not verify_signature(SECRET, BODY, None)
    assert not verify_signature(SECRET, BODY, "")
    sha1 = compute_signature(SECRET, BODY).replace("sha256=", "sha1=")
    assert not verify_signature(SECRET, BODY, sha1)
    assert not verify_signature(SECRET, BODY, "sha256=ｚｚ")  # ASCII 以外


def test_rejects_empty_secret():
    assert not verify_signature(b"", BODY, compute_signature(b"", BODY))
