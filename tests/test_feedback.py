import pytest
from config import settings
from feedback import signature, verify, feedback_url

def test_feedback_signature_and_replacement_value_binding(monkeypatch):
    monkeypatch.setattr(settings,"feedback_secret","x"*40)
    sig=signature("signal-123","good")
    assert verify("signal-123","good",sig)
    assert not verify("signal-123","late",sig)
    assert not verify("signal-123","invalid",sig)
    assert "/fb?" in feedback_url("https://example.test","signal-123","good")

def test_feedback_requires_secret(monkeypatch):
    monkeypatch.setattr(settings,"feedback_secret","")
    with pytest.raises(RuntimeError):
        signature("signal-123","good")
