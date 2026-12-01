package shop.core;

import java.util.List;
import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.data.jpa.repository.Modifying;
import org.springframework.data.jpa.repository.Query;

public interface OrderRepository extends JpaRepository<Order, Long> {
    List<Order> findByStatus(String status);

    @Modifying
    @Query("update PurchaseOrder o set o.status = 'SHIPPED' where o.id = :id")
    int markShipped(Long id);
}
