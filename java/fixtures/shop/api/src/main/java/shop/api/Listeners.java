package shop.api;

import org.springframework.amqp.rabbit.annotation.RabbitListener;
import org.springframework.kafka.annotation.KafkaListener;
import org.springframework.stereotype.Component;
import shop.core.OrderService;

@Component
public class Listeners {
    private final OrderService service;

    public Listeners(OrderService service) {
        this.service = service;
    }

    @KafkaListener(topics = {"payments", "refunds"})
    public void onPayment(String orderId) {
        service.ship(Long.valueOf(orderId));
    }

    @RabbitListener(queues = "returns")
    public void onReturn(String orderId) {
        service.ship(Long.valueOf(orderId));
    }
}
