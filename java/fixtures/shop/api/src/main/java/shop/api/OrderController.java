package shop.api;

import java.math.BigDecimal;
import java.util.List;
import org.springframework.web.bind.annotation.DeleteMapping;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PatchMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;
import shop.core.Order;
import shop.core.OrderRepository;
import shop.core.OrderService;
import shop.core.TagStore;

@RestController
@RequestMapping("/orders")
public class OrderController {
    static final String ONE = "/{id:\\d+}";

    private final OrderService service;
    private final OrderRepository orders;
    private final TagStore tags;

    public OrderController(OrderService service, OrderRepository orders, TagStore tags) {
        this.service = service;
        this.orders = orders;
        this.tags = tags;
    }

    /** The orders not yet shipped. */
    @GetMapping
    public List<Order> open() {
        return service.open();
    }

    @GetMapping(ONE)
    public Order one(@PathVariable Long id) {
        return orders.findById(id).orElseThrow();
    }

    @PostMapping
    public Order place(Long customerId, BigDecimal total) {
        return service.place(customerId, total);
    }

    @PutMapping(ONE + "/ship")
    public void ship(@PathVariable Long id) {
        service.ship(id);
    }

    @PatchMapping("{id}/tags")
    public void tag(@PathVariable Long id, String label) {
        tags.add(label);
    }

    @DeleteMapping(ONE)
    public void cancel(@PathVariable Long id) {
        orders.deleteById(id);
    }
}
