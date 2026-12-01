package shop.api;

import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.RequestMapping;

/** The contract, as a code generator would write it. */
@RequestMapping("/customers")
public interface CustomerApi {
    @GetMapping("/{id}")
    String name(@PathVariable Long id);
}
