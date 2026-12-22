"""Namespace authority of the reconciliation seam (TASK-72 gate 6, TASK-73).

The seam's contract after a backend flip: a window id the active backend
provably does not own is MUTE, never dead. ``_window_id_is_in_backend_namespace``
keeps reconciliation from killing it (None = unknown), while
``is_foreign_window_id`` is the positive foreignness claim a warning may
rest on. These tests pin both directions of the flip (herdr ids under hc,
hc ids under herdr): the mute-not-dead verdict and the warning's proof.
"""

from types import SimpleNamespace

from ccgram.multiplexer.reconciliation import (
    is_foreign_window_id,
    window_presence,
    window_snapshot,
)


def _backend(name: str) -> SimpleNamespace:
    return SimpleNamespace(capabilities=SimpleNamespace(name=name))


HERDR_ID = (
    "herdr-session-v1-61ba8fe8195eaf3d8b73302d8850132d6408703ca2cb7a11debd1f041ccc013d"
)
# The hc window id is the bare terminal address; the "hc:" prefix belongs
# to session-map keys, not to window ids.
HC_ID = "t7"


class TestIsForeignWindowId:
    def test_herdr_id_under_hc_backend_is_foreign(self) -> None:
        assert is_foreign_window_id(HERDR_ID, _backend("hc")) is True

    def test_hc_id_under_herdr_backend_is_foreign(self) -> None:
        assert is_foreign_window_id(HC_ID, _backend("herdr")) is True

    def test_hc_id_under_hc_backend_is_not_foreign(self) -> None:
        assert is_foreign_window_id(HC_ID, _backend("hc")) is False

    def test_herdr_id_under_herdr_backend_is_not_foreign(self) -> None:
        assert is_foreign_window_id(HERDR_ID, _backend("herdr")) is False

    def test_backend_without_validator_never_certifies_foreign(self) -> None:
        # A future backend name has no validator: no warning may claim
        # foreignness it cannot prove.
        assert is_foreign_window_id(HERDR_ID, _backend("future")) is False

    def test_backend_without_capabilities_never_certifies_foreign(self) -> None:
        # Old seam fakes with no capability declaration keep listing
        # semantics; they cannot certify foreignness either.
        assert is_foreign_window_id(HERDR_ID, object()) is False


class TestForeignIdsAreMuteNotDead:
    async def test_window_snapshot_foreign_id_is_unconfirmed(self) -> None:
        # Unconfirmed, not "gone": the (False, None) answer is what keeps
        # the dead-window path from unbinding a post-flip topic.
        confirmed, window = await window_snapshot(HERDR_ID, _backend("hc"))
        assert confirmed is False
        assert window is None

    async def test_window_presence_foreign_id_is_unknown(self) -> None:
        # None is "cannot say": every presence consumer (dead-window
        # detection, sync, dashboards, admin) must leave the binding alone.
        assert await window_presence(HERDR_ID, _backend("hc")) is None

    async def test_rollback_direction_hc_id_under_herdr_is_unknown(self) -> None:
        # Rolling the flip back must be as safe as the flip itself.
        assert await window_presence(HC_ID, _backend("herdr")) is None
