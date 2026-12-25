"""Status bar indicator for the web publisher."""

from ..base.status_button import StatusButton
from .publisher import WebPublisher

STATES = {"connected": "ok", "buffering": "warning", "error": "error"}


class WebPublisherIndicator(StatusButton):
    """Shows whether the web publisher reaches the server.

    Add it with ``window.add_to_status_bar(WebPublisherIndicator(publisher))``.
    """

    def __init__(self, publisher: WebPublisher, parent=None) -> None:
        super().__init__(parent=parent)
        self.publisher = publisher
        publisher.status_changed.connect(self.show_status)
        self.show_status(*publisher.status)

    def show_status(self, state: str, count: int, message: str) -> None:
        """Show ``state`` ("connected", "buffering" or "error") and ``message``."""
        if state == "connected":
            text = "Web OK"
        elif state == "buffering":
            text = f"Web: buffering {count}"
        else:
            text = "Web: error"
        self.set_state(STATES.get(state, "error"), text, message)
        self.update_popup()
