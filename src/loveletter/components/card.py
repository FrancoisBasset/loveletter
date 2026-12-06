from enum import StrEnum

from textual_image.widget import Image

from loveletter.utils import ASSETS_DIR


class CardValue(StrEnum):
    SPY = "spy"
    GUARD = "guard"
    PRIEST = "priest"
    BARON = "baron"
    HANDMAID = "handmaid"
    PRINCE = "prince"
    CHANCELLOR = "chancellor"
    KING = "king"
    COUNTESS = "countess"
    PRINCESS = "princess"


CARD_VALUES = tuple(CardValue)


class Card(Image, Renderable=Image._Renderable):
    def __init__(self, value: str, classes: str = "", *, hand_index: int | None = None):
        super().__init__(
            image=ASSETS_DIR / (value + ".png"),
            classes=f"card {classes}".strip(),
        )
        self.value = value
        self.hand_index = hand_index

    @staticmethod
    def get_translation(key: str) -> str:
        return {
            CardValue.SPY: "l'Espionne",
            CardValue.GUARD: "le Garde",
            CardValue.PRIEST: "le Prêtre",
            CardValue.BARON: "le Baron",
            CardValue.HANDMAID: "la Servante",
            CardValue.PRINCE: "le Prince",
            CardValue.CHANCELLOR: "le Chancelier",
            CardValue.KING: "le Roi",
            CardValue.COUNTESS: "la Comtesse",
            CardValue.PRINCESS: "la Princesse",
        }[key]
