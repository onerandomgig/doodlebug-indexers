package shop.core;

import jakarta.persistence.EntityManager;
import org.springframework.stereotype.Repository;

@Repository
public class TagStore {
    private final EntityManager entities;

    public TagStore(EntityManager entities) {
        this.entities = entities;
    }

    public void add(String label) {
        Tag tag = new Tag(label);
        entities.persist(tag);
    }
}
