package shop.core;

import java.math.BigDecimal;
import java.util.List;

public interface OrderService {
    Order place(Long customerId, BigDecimal total);

    void ship(Long orderId);

    List<Order> open();
}
