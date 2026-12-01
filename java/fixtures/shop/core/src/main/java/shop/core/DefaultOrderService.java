package shop.core;

import java.math.BigDecimal;
import java.util.List;
import org.springframework.context.ApplicationEventPublisher;
import org.springframework.stereotype.Service;

@Service
public class DefaultOrderService implements OrderService {
    private final OrderRepository orders;
    private final CustomerRepository customers;
    private final ApplicationEventPublisher events;

    public DefaultOrderService(OrderRepository orders, CustomerRepository customers, ApplicationEventPublisher events) {
        this.orders = orders;
        this.customers = customers;
        this.events = events;
    }

    @Override
    public Order place(Long customerId, BigDecimal total) {
        Customer customer = customers.findById(customerId).orElseThrow();
        Order order = orders.save(new Order(customer, total));
        events.publishEvent(new OrderPlaced(order.getId()));
        return order;
    }

    @Override
    public void ship(Long orderId) {
        orders.markShipped(orderId);
    }

    @Override
    public List<Order> open() {
        return orders.findByStatus("NEW");
    }
}
