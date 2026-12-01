package shop.api;

import org.springframework.stereotype.Controller;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestMethod;
import shop.core.AuditLog;

@Controller
public class LegacyController {
    private final AuditLog audit;

    public LegacyController(AuditLog audit) {
        this.audit = audit;
    }

    @RequestMapping(value = "/legacy/count", method = {RequestMethod.GET, RequestMethod.POST})
    public String count() {
        return "count:" + audit.customers();
    }

    @RequestMapping("/legacy/ping")
    public String ping() {
        return "pong";
    }
}
