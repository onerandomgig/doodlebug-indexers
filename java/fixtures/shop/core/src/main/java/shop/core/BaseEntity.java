package shop.core;

import jakarta.persistence.GeneratedValue;
import jakarta.persistence.Id;
import jakarta.persistence.MappedSuperclass;
import java.time.Instant;

/** What every stored thing has: an id and when it was made. */
@MappedSuperclass
public abstract class BaseEntity {
    @Id
    @GeneratedValue
    protected Long id;

    protected Instant createdAt = Instant.now();

    public Long getId() {
        return id;
    }
}
