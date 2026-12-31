"""Token behaviour after the python-jose -> PyJWT swap (Phase 8): same wire format, same rejections."""
import time
import uuid

import jwt
import pytest
from fastapi import HTTPException

from app.core.config import get_settings
from app.core.security import create_token, decode_token


def _forge(payload, key=None, alg="HS256"):
    return jwt.encode(payload, key or get_settings().jwt_secret_key, algorithm=alg)


def test_roundtrip_keeps_claims():
    uid = uuid.uuid4()
    p = decode_token(create_token(uid, "clinician"))
    assert str(p.sub) == str(uid) and p.role == "clinician" and p.token_type == "access"


def test_tokens_in_the_old_format_still_verify():
    # python-jose emitted standard HS256 JWTs with int exp; sessions issued before the swap must stay valid.
    tok = _forge({"sub": str(uuid.uuid4()), "role": "admin", "exp": int(time.time()) + 60, "token_type": "access"})
    assert decode_token(tok).role == "admin"


@pytest.mark.parametrize("make", [
    lambda: _forge({"sub": "x", "role": "admin", "exp": int(time.time()) - 5, "token_type": "access"}),                    # expired
    lambda: _forge({"sub": "x", "role": "admin", "exp": int(time.time()) + 60, "token_type": "access"}, key="wrong" * 10),  # bad signature
    lambda: _forge({"sub": "x", "role": "admin", "token_type": "access"}),                                                  # no exp
    lambda: jwt.encode({"sub": "x", "role": "admin", "exp": int(time.time()) + 60}, None, algorithm="none"),                # alg=none
    lambda: "not.a.jwt",
])
def test_bad_tokens_are_401(make):
    with pytest.raises(HTTPException) as e:
        decode_token(make())
    assert e.value.status_code == 401


def test_algorithm_confusion_is_rejected():
    tok = _forge({"sub": "x", "role": "admin", "exp": int(time.time()) + 60, "token_type": "access"}, alg="HS512")
    with pytest.raises(HTTPException):
        decode_token(tok)
