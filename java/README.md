# Java indexer

Reads a git repository written in Java that builds with Maven or Gradle: one with a `pom.xml`, `build.gradle` or `build.gradle.kts` and `.java` sources under `src/main/java`. A Gradle project with Kotlin production code goes to the Kotlin indexer instead, which reads its Java with this indexer's plugin (below).

## How it works

1. `indexer.py` builds the project with its own build tool and a small javac plugin, `AtlasPlugin.java` (`-Xplugin:CodeAtlas`). Nothing in the project's build files changes. Gradle gets an init script, `atlas.init.gradle`, that adds the plugin to every `compileJava`. Maven is told to fork its compiler and run `Javac.java` instead of `javac` (`-Dmaven.compiler.fork=true -Dmaven.compiler.executable=…`), which reads Maven's options, adds the plugin to the processor path (or the class path, so annotation processors such as Lombok are still found where they were) and runs the JDK's own compiler. Maven writes only to `target/`. A `pom.xml` at the top means Maven, else Gradle; the project's `mvnw` or `gradlew` is used when it has one, else `mvn` or `gradle` from the PATH.
2. After javac has attributed each class, the plugin writes down every class, method, constructor and field, and every method call, `new` and method reference as javac resolved it, so overloads, inheritance and generics are javac's, never a guess from a name. The rows are the Kotlin plugin's (`P`, `C`, `F`, `E`) in the same place, `.atlas-ir/<path>.tsv` at the top of the checkout, plus three both plugins now write for framework adapters: annotations with their values (`A`), fields (`V`) and supertypes' type arguments (`G`, as in `JpaRepository<Owner, Integer>`). A call also carries the static type it is made on and the types of what it is given. Field initializers and initializer blocks are recorded as calls of the constructors that run them. A method that overrides another is in that one's `implementations`, so a call to an injected interface leads to its `@Service`.
3. `facts.py` turns the rows into modules, files, types and functions. A module is any Maven or Gradle project with a `src/main/java` folder; it depends on another when its `pom.xml` names that one's `artifactId`, or its Gradle file names it with `project(":x")`. Layers come from Spring's annotations where there are any (`@RestController` is REST API, `@Entity` is Model, a repository is Data access, `@Configuration` is Wiring), else from folder and file names. Calls into JDBC, JPA, Spring Data, Hibernate, jOOQ and MyBatis are `Database` boundaries, Jedis, Lettuce and Spring Data Redis are `Redis`, and `RestTemplate`, `RestClient`, `WebClient`, `java.net.http`, OkHttp and Feign are `HTTP client`.
4. `../jvm/spring.py`, shared with the Kotlin indexer, finds what Spring declares, from the annotations javac resolved:
   - Routes: a `@RestController` or `@Controller`'s `@GetMapping`, `@PostMapping`, `@PutMapping`, `@PatchMapping`, `@DeleteMapping` and `@RequestMapping(method = …)` methods, under the class's `@RequestMapping` path. A mapping on an interface the controller implements counts, as generated OpenAPI interfaces have. A `@RequestMapping` with no method is `ANY`. `{id:\d+}` is `{id}`. A route's title is its Javadoc's first sentence, else its method's name in words.
   - Background work: `@Scheduled` methods, caller Background; `@KafkaListener`, `@RabbitListener`, `@JmsListener` and `@SqsListener` methods (and `@KafkaHandler`/`@RabbitHandler` methods of a class-level listener), the broker as caller and the topics or queues as path.
   - Events: a call to `publishEvent` with an event of some type is a call to each `@EventListener` or `@TransactionalEventListener` method for that type or a supertype, and to an `ApplicationListener<T>`'s `onApplicationEvent`.
   - Tables: with no Flyway migrations, the `@Entity` classes are the schema: `@Table`'s name, else the class's in snake case, as Spring Boot names it; columns from fields (`@Column` names, `@Id` keys, `@Embedded` fields, `@MappedSuperclass` parents); foreign keys from `@ManyToOne` and `@OneToOne` (`@JoinColumn`, else `<field>_id`), a `@OneToMany` with a `@JoinColumn`, and a `@ManyToMany`'s join table. An entity that extends another shares its table unless the parent's `@Inheritance` says `JOINED` or `TABLE_PER_CLASS`.
   - Data access: a call on a Spring Data repository (an interface extending one of Spring Data's `…Repository<T, ID>`) reads `T`'s table when its method is named `find…`, `get…`, `count…`, `exists…` and the like, and writes it for `save…`, `delete…` and the like, or a `@Modifying` or `UPDATE`/`DELETE` `@Query`. `EntityManager.persist`, `merge` and `remove` write their entity's table. These are each calling function's `modelAccess`. SQL in strings, such as `JdbcTemplate`'s, is read by `atlas/domain.py` as for any language; Flyway migrations, when there are any, are the schema.
5. `runs.py` answers `atlas/background.py`: a call in a lambda with parameters is handed over (the plugin notes it), and a function repeats when it schedules on a `ScheduledExecutorService`, a `Timer` or a `TaskScheduler`, or starts a thread that sleeps. `sql_text` (`../jvm/sql.py`) keeps only strings and text blocks that read as SQL, so a field named `owners` is not the `owners` table.

## What it needs

- A JDK, 17 or later. Maven runs on the newest one installed. Gradle runs on the newest one its version supports (Gradle 7.4 needs Java 17 or older, say), and a Gradle toolchain must find the JDK it names: a project with `JavaLanguageVersion.of(17)` needs a JDK 17 installed, unless its settings use the foojay resolver to download one. Either says so in one line when it is missing.
- The project must compile with `mvn compile` or `gradle compileJava`, which fetches its dependencies the first time. Tests are not compiled.
- Nothing is installed: the plugin is compiled from source with the JDK into the build's scratch folder each time.

## Mixed Kotlin and Java

A Gradle project with both is the Kotlin indexer's. When a module has a `src/main/java` folder too, the same Gradle build runs `compileKotlin` with the Kotlin plugin and `compileJava` with this one, both writing to `.atlas-ir/`, and the Kotlin indexer reads both languages into one map. A call across the two is found by its key; where the two compilers name a type differently (`kotlin.String` and `java.lang.String`, `kotlin.Int` and `int`, Kotlin's collections and Java's) the names are matched up. A Maven project with Kotlin is read for its Java only.

## What is approximate

- The schema from entities is what Spring Boot's default naming makes of it; a custom naming strategy, `@AttributeOverride`, `@SecondaryTable`, `@ElementCollection` tables and a `@ManyToMany`'s default join table name are not followed exactly. Cascades are not followed: `save(owner)` writes `owners`, not its pets.
- A repository method is a read or a write by its name; a custom fragment's methods with other names touch no table.
- In a Kotlin repository with JPA entities, only SQL strings are searched for table names, as in Java (so `"owners/findOwners"` is not the `owners` table). That is decided while indexing: `python3 atlas/domain.py` redoing such a snapshot by itself searches all of a function's text, as for other Kotlin.
- Javadoc is read from the text above a declaration; `{@link X}` becomes `X`.

## What it does not see

- Methods an annotation processor adds, such as Lombok's getters and constructors: they are in no source text. Calls to them are external calls by name.
- Generated sources (MapStruct, OpenAPI generators, `target/generated-sources`), test code, and static initializers and static field initializers.
- An anonymous class's methods are recorded, but nothing calls them except through the interface they implement.
- Spring's own calls: `@ModelAttribute` and `@InitBinder` methods run before handlers, filters, interceptors, `@Bean` methods, aspects and `@Transactional` boundaries. Functional routes (`RouterFunction`), Spring WebFlux's annotations work like MVC's but reactive chains are calls like any other.
- `@Scheduled` set up in code (`SchedulingConfigurer`), listeners registered by hand (a `MessageListenerContainer`), and topics held in properties (`${...}` is kept as written).
- MyBatis XML mappers and SQL outside the Java code.
- Argument facts and guards (`callFacts`, `defaults`) are not recorded, which `indexers/README.md` allows. There is no `code_regions`, so a commit's removed lines are counted per file.
