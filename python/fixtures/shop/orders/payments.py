from typing import Protocol


class PaymentGateway(Protocol):
    def charge(self, order_id: int, cents: int) -> str: ...


class CardGateway:
    def charge(self, order_id: int, cents: int) -> str:
        return f"card-{order_id}-{cents}"
