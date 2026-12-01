package shop.api;

import org.springframework.web.bind.annotation.RestController;
import shop.core.CustomerRepository;

@RestController
public class CustomerController implements CustomerApi {
    private final CustomerRepository customers;

    public CustomerController(CustomerRepository customers) {
        this.customers = customers;
    }

    @Override
    public String name(Long id) {
        return customers.findById(id).map(c -> c.getName()).orElse("");
    }
}
