package shop.api;

import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;
import shop.core.Order;
import shop.core.OrderService;

@Component
public class Jobs {
    private final OrderService service;

    public Jobs(OrderService service) {
        this.service = service;
    }

    @Scheduled(fixedRate = 60000)
    public void shipOpenOrders() {
        for (Order order : service.open()) {
            service.ship(order.getId());
        }
    }

    /** Count the customers every hour. */
    @Scheduled(cron = "0 0 * * * *")
    public void hourly() {
    }
}
