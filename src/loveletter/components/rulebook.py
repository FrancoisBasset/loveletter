from typing import ClassVar

from textual.binding import Binding
from textual.geometry import Size
from textual_image.widget import Image, SixelImage

from loveletter.utils import ASSETS_DIR

VIEW_COUNT = 9


class Rulebook(Image, Renderable=Image._Renderable, can_focus=True):
    BINDINGS: ClassVar[list[Binding]] = [
        Binding("left", "turn_page(-1)", "Page précédente", key_display="←"),
        Binding("right", "turn_page(1)", "Page suivante", key_display="→"),
        Binding("escape", "app.toggle_rulebook", "Fermer", key_display="Échap"),
    ]

    def __init__(self) -> None:
        # Sixel draws a whole raster at once, so it needs a separate area from the board.
        super().__init__(classes="sixel" if Image is SixelImage else None)
        self.display = False
        self.view = 1

    def _page_bounds(self, container: Size) -> Size:
        width_percent = 58 if self.has_class("sixel") else 80
        return Size(
            max(1, container.width * width_percent // 100),
            max(1, container.height * 78 // 100),
        )

    def get_content_width(self, container: Size, viewport: Size) -> int:
        bounds = self._page_bounds(container)
        width = super().get_content_width(bounds, viewport)
        height = super().get_content_height(bounds, viewport, width)
        # Fit the width again at the rounded row height to avoid a blank column.
        return super().get_content_width(Size(width, height), viewport)

    def get_content_height(self, container: Size, viewport: Size, width: int) -> int:
        return super().get_content_height(self._page_bounds(container), viewport, width)

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if (
            action == "turn_page"
            and isinstance(parameters[0], int)
            and not 1 <= self.view + parameters[0] <= VIEW_COUNT
        ):
            return None
        return True

    def action_turn_page(self, offset: int) -> None:
        self.show_view(self.view + offset)

    def show_view(self, view: int) -> None:
        self.view = view
        self.image = ASSETS_DIR / "rulebook" / f"view-{view:02}.jpg"
        self.screen.sub_title = f"Livret · {view}/{VIEW_COUNT}"
        self.refresh_bindings()

    def open(self) -> None:
        self.show_view(1)
        self.display = True
        self.focus()

    def close(self) -> None:
        self.image = None
        self.display = False
        self.screen.sub_title = None
