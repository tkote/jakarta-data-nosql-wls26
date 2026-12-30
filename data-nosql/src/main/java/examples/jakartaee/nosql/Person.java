package examples.jakartaee.nosql;

import jakarta.nosql.Column;
import jakarta.nosql.Entity;
import jakarta.nosql.Id;

/**
 * Jakarta NoSQL を通じて Oracle NoSQL に保存する Person ドキュメント。
 */
@Entity("Person")
public class Person {

    @Id
    private String id;

    @Column
    private String name;

    @Column
    private String city;

    /**
     * Jakarta NoSQL のマッパーと JSON-B が使う、空の Person を作る。
     */
    public Person() {
    }

    /**
     * Person を作る。
     *
     * @param id Person の識別子
     * @param name 名前
     * @param city 住んでいる都市
     */
    public Person(String id, String name, String city) {
        this.id = id;
        this.name = name;
        this.city = city;
    }

    public String getId() {
        return id;
    }

    public void setId(String id) {
        this.id = id;
    }

    public String getName() {
        return name;
    }

    public void setName(String name) {
        this.name = name;
    }

    public String getCity() {
        return city;
    }

    public void setCity(String city) {
        this.city = city;
    }
}
