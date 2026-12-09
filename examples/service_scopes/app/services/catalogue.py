from dataclasses import dataclass
from typing import TYPE_CHECKING, Optional

from patera import Service

if TYPE_CHECKING:
    from app import App  # noqa: F401 - used in quoted generic bases


@dataclass(frozen=True)
class Product:
    id: int
    name: str
    price: float  # in the base currency


class Catalogue(Service["App"]):
    """
    Application-scoped (the default): one instance shared by every request.
    It holds data that is the same for everybody.
    """

    def init(self) -> None:
        self._products = {
            1: Product(1, "Green tea", 4.50),
            2: Product(2, "Espresso beans", 12.90),
            3: Product(3, "Ceramic mug", 9.00),
        }

    def all(self) -> list[Product]:
        return list(self._products.values())

    def get(self, product_id: int) -> Optional[Product]:
        return self._products.get(product_id)
