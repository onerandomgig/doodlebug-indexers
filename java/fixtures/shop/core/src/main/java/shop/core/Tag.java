package shop.core;

import jakarta.persistence.Entity;

@Entity
public class Tag extends BaseEntity {
    private String label;

    public Tag(String label) {
        this.label = label;
    }

    protected Tag() {
    }
}
