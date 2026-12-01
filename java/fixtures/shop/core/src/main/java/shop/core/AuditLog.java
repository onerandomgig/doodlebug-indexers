package shop.core;

import org.springframework.context.event.EventListener;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

@Component
public class AuditLog {
    private final JdbcTemplate jdbc;

    public AuditLog(JdbcTemplate jdbc) {
        this.jdbc = jdbc;
    }

    @EventListener
    public void onPlaced(OrderPlaced event) {
        jdbc.update("UPDATE customers SET email_address = email_address WHERE id = ?", event.orderId());
    }

    /** How many customers there are, from SQL. */
    public long customers() {
        return jdbc.queryForObject("SELECT count(*) FROM customers", Long.class);
    }
}
