package examples.jakartaee.nosql;

import java.util.List;

import jakarta.data.repository.CrudRepository;
import jakarta.data.repository.Repository;

/**
 * サンプルの WebLogic NoSQL System Resource を使う Jakarta Data のリポジトリ。
 */
@Repository(dataStore = "nosql/person")
public interface PersonRepository extends CrudRepository<Person, String> {

    /**
     * Jakarta Data の derived query（メソッド名から作られる検索）で、指定した都市の人を探す。
     *
     * @param city 検索する都市
     * @return 条件に合う人の一覧
     */
    List<Person> findByCity(String city);
}
