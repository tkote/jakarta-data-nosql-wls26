package examples.jakartaee.nosql;

import java.net.URI;
import java.util.List;

import jakarta.enterprise.context.RequestScoped;
import jakarta.inject.Inject;
import jakarta.ws.rs.Consumes;
import jakarta.ws.rs.DELETE;
import jakarta.ws.rs.GET;
import jakarta.ws.rs.POST;
import jakarta.ws.rs.Path;
import jakarta.ws.rs.PathParam;
import jakarta.ws.rs.Produces;
import jakarta.ws.rs.QueryParam;
import jakarta.ws.rs.WebApplicationException;
import jakarta.ws.rs.core.Context;
import jakarta.ws.rs.core.MediaType;
import jakarta.ws.rs.core.Response;
import jakarta.ws.rs.core.UriInfo;

/**
 * Oracle NoSQL に対して Jakarta Data の操作を試す REST リソース。
 */
@Path("/people")
@RequestScoped
@Produces(MediaType.APPLICATION_JSON)
@Consumes(MediaType.APPLICATION_JSON)
public class PersonResource {

    @Inject
    private PersonRepository repository;

    /**
     * 全員を一覧にする。city を指定したときは都市で検索する。
     *
     * @param city 都市での絞り込み（省略可）
     * @return 条件に合う人の一覧
     */
    @GET
    public List<Person> list(@QueryParam("city") String city) {
        if (city != null && !city.isBlank()) {
            return repository.findByCity(city);
        }
        try (var people = repository.findAll()) {
            return people.toList();
        }
    }

    /**
     * 1人だけ検索する。
     *
     * @param id Person の識別子
     * @return Person を含むレスポンス（見つからなければ 404）
     */
    @GET
    @Path("/{id}")
    public Response find(@PathParam("id") String id) {
        return repository.findById(id)
            .map(person -> Response.ok(person).build())
            .orElseGet(() -> Response.status(Response.Status.NOT_FOUND).build());
    }

    /**
     * Person を作成する（同じ id があれば置き換える）。
     *
     * @param person リクエストの本文
     * @param uriInfo リクエスト URI の情報
     * @return 201 Created のレスポンス
     */
    @POST
    public Response save(Person person, @Context UriInfo uriInfo) {
        validate(person);
        Person saved = repository.save(person);
        URI location = uriInfo.getAbsolutePathBuilder()
            .segment(saved.getId())
            .build();
        return Response.created(location).entity(saved).build();
    }

    /**
     * id を指定して Person を削除する。
     *
     * @param id Person の識別子
     * @return 204 No Content のレスポンス
     */
    @DELETE
    @Path("/{id}")
    public Response delete(@PathParam("id") String id) {
        repository.deleteById(id);
        return Response.noContent().build();
    }

    private void validate(Person person) {
        if (person == null
            || person.getId() == null
            || person.getId().isBlank()
            || person.getName() == null
            || person.getName().isBlank()) {
            throw new WebApplicationException(
                "Both id and name are required",
                Response.Status.BAD_REQUEST);
        }
    }
}
