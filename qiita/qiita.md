# Jakarta Data & Jakarta NoSQL を WebLogic Server 26 で試してみた

## 1. はじめに

WebLogic Server 26.1.0 で、**NoSQL System Resource**（以下、NoSQL リソース）が新しく加わりました。JDBC データソースの NoSQL 版のようなもので、NoSQL データベースへの接続をサーバー側で定義し、JNDI でアプリケーションに提供します。アプリケーションは **Jakarta Data** のリポジトリを使って、NoSQL データベースを読み書きします。

この記事では、WebLogic Server 26 に付属するサンプル（`javaee11/data-nosql`）をベースに、次のことを試します。

- OCI の Compute インスタンス上で、podman を使って WebLogic Server 26 のコンテナを動かす
- OCI NoSQL Database Cloud Service にテーブルを作る
- WebLogic Server の NoSQL リソースを、**REST 管理 API** で構成する
- Jakarta Data + JAX-RS のアプリケーションをビルド・デプロイし、Cloud Service のテーブルにデータを作成・参照・削除する
- おまけとして、Remote Console（ホスト版）をデプロイし、NoSQL リソースを画面で確認する

サンプルはオンプレミスの Oracle NoSQL（コンテナ版）を前提にしていますが、この記事では **OCI NoSQL Database Cloud Service にインスタンス・プリンシパルで接続**します。

## 2. Jakarta Data & Jakarta NoSQL を用いることのメリット

**Jakarta Data** は、Jakarta EE 11 で加わったデータアクセスの仕様です。リポジトリのインタフェースを書くだけで、基本的な CRUD や検索の実装が手に入ります。

```java
@Repository(dataStore = "nosql/person")
public interface PersonRepository extends CrudRepository<Person, String> {
    List<Person> findByCity(String city);   // メソッド名から検索が作られる
}
```

**Jakarta NoSQL** は、NoSQL データベースのための標準的なマッピングの仕様です。`@Entity`、`@Id`、`@Column` といった注釈で、Java のクラスと NoSQL のデータを対応付けます。

組み合わせると、次のような利点があります。

- **データアクセスのコードがほとんど要らない**: 実装クラスを書かずに、`save()`、`findById()`、`findAll()`、`deleteById()` や、`findByCity()` のようなメソッド名からの検索（derived query）が使えます。
- **特定のデータベースの API に縛られない**: アプリケーションは Jakarta の標準 API だけを使います。どの NoSQL データベースに接続するかは、プロバイダーの設定で決まります。
- **接続の設定をアプリケーションから切り離せる**: WebLogic Server では、接続先や認証の設定を NoSQL リソースとしてサーバー側で持ちます。アプリケーションは JNDI 名で参照するだけなので、接続先が変わってもアプリケーションを作り直す必要がありません。
- **アプリケーションが小さい**: API、実装（Eclipse JNoSQL）、Oracle NoSQL のドライバーは WebLogic Server が提供します。今回作った WAR は約 8KB で、中身はアプリケーションのクラスと記述子だけです。

## 3. WebLogic Server 26 におけるサポート

WebLogic Server 26.1.0 は Jakarta EE 11 に対応したアプリケーションサーバーです。Jakarta Data と Jakarta NoSQL のために、次のものが用意されています。

- **NoSQL System Resource**（MBean は `NoSQLSystemResource`）: プロバイダー、データベースの種類、JNDI 名、接続のプロパティ、ターゲットを設定します。使えるのは 26.1.0 以降のドメインです。
- **Eclipse JNoSQL の同梱**: Jakarta NoSQL の実装である Eclipse JNoSQL 1.1.20 が `oracle_common/modules/` に入っています。プロバイダーは Oracle NoSQL のほか、MongoDB、Couchbase、CouchDB、DynamoDB、Elasticsearch、Solr の jar も同梱されています。Oracle NoSQL の Java SDK（`nosqldriver-5.4.21.jar`）も入っています。
- **管理ツール**: WLST、REST 管理 API、Remote Console（Edit Tree → Services → NoSQL System Resources）で構成できます。
- **監視**: 実行時の MBean（`NoSQLSystemResourceRuntime`）で、状態、接続の作成に成功・失敗した回数、最後のエラーメッセージなどが見られます。

Oracle NoSQL のプロバイダーは、接続先の種類を `jnosql.oracle.nosql.deployment` プロパティで選びます。同梱の jar で確認したところ、次の7つの値がありました。

| 値 | 認証方法 |
|---|---|
| `ON_PREMISES` | オンプレミスの Oracle NoSQL（既定値） |
| `CLOUD_API_KEY` | OCI の API キー |
| `CLOUD_INSTANCE_PRINCIPAL` | OCI Compute のインスタンス・プリンシパル |
| `CLOUD_RESOURCE_PRINCIPAL` | OCI Functions などのリソース・プリンシパル |
| `CLOUD_INSTANCE_OBO_USER` | インスタンス上でユーザーの代理として認証 |
| `CLOUD_SECURITY_TOKEN` | セッション・トークン |
| `CLOUD_OKE_WORKLOAD_IDENTITY` | OKE のワークロード・アイデンティティ |

クラウド向けの値がそろっていて、OCI NoSQL Database Cloud Service にも接続できます。WebLogic Server の NoSQL リソースから Cloud Service に接続する構成は、Oracle がサポートしています（Oracle の開発チームに確認しました）。今回はこのうち `CLOUD_INSTANCE_PRINCIPAL` を使いました。

## 4. WebLogic Server のインストール

今回は OCI の Compute インスタンス（Oracle Linux 8）上で、podman を使って WebLogic Server 26 の公式コンテナイメージを動かします。

### 4.1 Oracle Container Registry の準備

WebLogic Server のイメージは Oracle Container Registry から取得します。

1. Oracle Container Registry に Oracle アカウントでサインインします。
2. Middleware → weblogic のリポジトリを開き、ライセンス条項に同意します。
3. 右上のユーザー名 → **Auth Token** から **Secret Key** を生成し、控えておきます（ログインのパスワードの代わりに使います）。

podman でログインします。パスワードを聞かれたら Secret Key を入力します。

```sh
podman login container-registry-sydney.oracle.com
```

:::note warn
ログインしたレジストリと、`podman run` で指定するイメージのレジストリ（ホスト名）はそろえてください。後の `start.sh` で `container-registry.oracle.com` のイメージを使う場合は、`podman login container-registry.oracle.com` も必要です。シドニーのミラーを使う場合は、イメージ名のホスト名も `container-registry-sydney.oracle.com` にします。
:::

### 4.2 domain.properties を作って起動する

このイメージは、初回起動時に空のドメイン（`base_domain`）を作ります。そのとき、管理ユーザーの名前とパスワードを `/u01/oracle/properties/domain.properties` から読みます。作業用のフォルダに `domain.properties` を作ります。

```properties:domain.properties
username=admin
password=<管理ユーザーのパスワード>
```

同じフォルダに `start.sh` を置きます。フォルダごと `/u01/oracle/properties` にマウントして起動します。

```bash:start.sh
#!/bin/bash

TAG=26.1.0.0-generic-jdk21-ol8

cd -- "$(dirname -- "${BASH_SOURCE[0]}")" || exit 1

podman run -d -p 7001:7001 -p 9002:9002 \
    --name weblogic \
    -v "$PWD:/u01/oracle/properties:Z" \
    container-registry.oracle.com/middleware/weblogic:$TAG
```

```sh
./start.sh
podman ps     # STATUS が (healthy) になるまで待つ
```

- **7001**: アプリケーション用のポート（HTTP）
- **9002**: 管理ポート（SSL 専用）。このイメージは管理ポートが有効になっているので、WLST や REST API で設定を変えるときは 9002 に接続します。

:::note info
`domain.properties` が読まれるのは、ドメインを初めて作るときだけです。ドメインを作ったときに、同じ内容が `boot.properties` に書き出されます。
:::

### 4.3 WLST で接続するときの注意

9002 番ポートの証明書は、ドメインごとに生成されるデモ CA（`CertGenCA_base_domain`）が発行しています。製品共通の `DemoTrust.jks` にはこの CA が入っていないので、`-Dweblogic.security.TrustKeyStore=DemoTrust` を指定しても接続できません。ドメインの `security/DemoTrust.p12` を信頼させます。

また、このイメージの `wlst.sh` は `JAVA_OPTIONS` を読まず、`WLST_PROPERTIES` だけを Java に渡します。

```sh
export WLST_PROPERTIES="-Dweblogic.security.TrustKeyStore=CustomTrust \
 -Dweblogic.security.CustomTrustKeyStoreFileName=/u01/oracle/user_projects/domains/base_domain/security/DemoTrust.p12 \
 -Dweblogic.security.CustomTrustKeyStoreType=PKCS12 \
 -Dweblogic.security.CustomTrustKeyStorePassPhrase=DemoTrustKeyStorePassPhrase"

# ホストから値を書かずに -e で渡すと、ホストの環境変数がそのままコンテナに渡る
podman exec -it -e WLST_PROPERTIES weblogic wlst.sh
```

```python
wls:/offline> connect('admin', '<パスワード>', 't3s://localhost:9002')
```

## 5. OCI NoSQL Database Cloud Service のテーブルを作成する

### 5.1 テーブルの構造

Jakarta NoSQL の実装である JNoSQL の Oracle NoSQL プロバイダーは、**決まった形のテーブル**を使います。エンティティごとにテーブルを作るのではなく、`jnosql.document.database` プロパティの名前でテーブルを1つ作り、すべてのエンティティをそこに入れます。

同梱の `jnosql-oracle-nosql-1.1.20.jar` の `TableCreationConfiguration` には、次の DDL が固定の文字列として入っています。

```sql
CREATE TABLE if not exists %s (id STRING, entity STRING, content JSON, primary key (id))
```

`%s` に入るのはテーブル名だけです。エンティティのフィールドは列にならず、すべて `content` の JSON に入ります。

| 列 | 中身 |
|---|---|
| `id` | `<エンティティ名>:<ID>`（例: `Person:1`）。主キー |
| `entity` | エンティティ名（例: `Person`） |
| `content` | エンティティのフィールドを JSON にしたもの |

プロバイダーは起動時に `CREATE TABLE IF NOT EXISTS` を実行するので、テーブルを自動で作らせることもできます。今回は容量を自分で決めるために、OCI CLI で先に作りました。先に作る場合も、**この形で作る必要があります**。

### 5.2 OCI CLI でテーブルを作る

WebLogic Server を動かしている Compute インスタンスから、インスタンス・プリンシパルで作ります（インスタンスが入った動的グループに、NoSQL のテーブルを管理できるポリシーが必要です）。

```sh
oci nosql table create --auth instance_principal --region ap-tokyo-1 \
  --compartment-id <コンパートメントの OCID> \
  --name person_catalog \
  --ddl-statement "CREATE TABLE IF NOT EXISTS person_catalog (id STRING, entity STRING, content JSON, PRIMARY KEY (id))" \
  --table-limits '{"maxReadUnits":50,"maxWriteUnits":50,"maxStorageInGBs":1,"capacityMode":"PROVISIONED"}' \
  --wait-for-state SUCCEEDED
```

```sh
oci nosql table get --auth instance_principal --region ap-tokyo-1 \
  --compartment-id <コンパートメントの OCID> --table-name-or-id person_catalog
```

Compute インスタンスは別のリージョンにあっても構いません（今回は us-ashburn-1 のインスタンスから ap-tokyo-1 にテーブルを作りました）。

:::note warn
プロビジョニングの容量で作ったテーブルは、置いておくだけで課金されます。試し終わったら `oci nosql table delete` で削除してください。
:::

## 6. WebLogic Server の NoSQL リソースを構成する

サンプルには WLST のスクリプト（`configure-nosql.py`）が付いていますが、今回は同じ構成を **REST 管理 API** で行う Python のスクリプト `nosql_resource.py`（requests を使用）を作りました。同じ処理を curl + jq で書いた `nosql_resource.sh` もあります。

### 6.1 REST API での構成の流れ

ベース URL は `https://<ホスト>:9002/management/weblogic/latest/edit` です。POST と DELETE には `X-Requested-By` ヘッダーが必要です。

| 順番 | メソッドとパス | 本文 |
|---|---|---|
| ① 編集開始 | `POST /changeManager/startEdit` | `{}` |
| ② リソース作成 | `POST /noSQLSystemResources` | `{"name":"personNoSqlResource","descriptorFileName":"nosql/personNoSqlResource-nosql.xml"}` |
| ③ 属性 | `POST /noSQLSystemResources/personNoSqlResource/noSQLResource` | `{"providerName":"oracle-nosql","databaseType":"DOCUMENT","JNDIName":"nosql/personNoSqlResource","defaultResource":false}` |
| ④ プロパティ | `POST .../noSQLResource/properties/properties` | `{"name":"jnosql.oracle.nosql.host","value":"ap-tokyo-1"}`（1件ずつ） |
| ⑤ ターゲット | `POST /noSQLSystemResources/personNoSqlResource` | `{"targets":[{"identity":["servers","AdminServer"]}]}` |
| ⑥ 確定 | `POST /changeManager/activate` | `{}` |

④ で設定したプロパティは次のとおりです。

| プロパティ | 値 |
|---|---|
| `jnosql.document.database` | `person_catalog`（テーブル名） |
| `jnosql.oracle.nosql.deployment` | `CLOUD_INSTANCE_PRINCIPAL` |
| `jnosql.oracle.nosql.host` | `ap-tokyo-1`（リージョン ID でよい。ドライバーがエンドポイントに変換する） |
| `jnosql.oracle.nosql.compartment` | `<コンパートメントの OCID>` |
| `jnosql.oracle.nosql.table.read.limit` / `write.limit` / `storage.gb` | `50` / `50` / `1`（起動時の `CREATE TABLE IF NOT EXISTS` 用。作ったテーブルと同じ値） |

パスワードなどは、`value` の代わりに `encryptedValue` で送ると暗号化して保存されます。

### 6.2 REST API でハマったところ

実際に試すと、ドキュメントからは分からない動きがいくつかありました。

- **パスは `noSQLSystemResources`（先頭が小文字）**: `NoSQLSystemResources` だと 404 になります。
- **作成時は `name` だけだと失敗する**: 「wrong number of arguments: 0 expected: 2」になります。`descriptorFileName` も一緒に送ります。
- **作成直後に 400 が返るが、リソースはできている**: 「ProviderName is a required value」という検証エラーです。続けて ③ で属性を設定すれば問題ありません。
- **同じ編集セッションで削除→作成すると「Bean already exists」**: 古い記述子が activate まで残るためです。作り直すときは、先に削除を activate してから別のセッションで作ります。
- **存在しないサーバーをターゲットにしてもエラーにならない**: 黙って無視され、ターゲットの無いリソースができます。作成前にサーバーがあるかを確認します。

### 6.3 nosql_resource.py の要所

環境ごとに違う値（接続先、リソース名、プロパティの値）は `.env` に切り出しました。

```sh:.env（抜粋）
WLS_ADMIN_URL=https://localhost:9002
WLS_ADMIN_USER=admin
WLS_ADMIN_PASSWORD=<パスワード>
WLS_INSECURE=true
NOSQL_RESOURCE_NAME=personNoSqlResource
NOSQL_DATABASE=person_catalog
NOSQL_DEPLOYMENT=CLOUD_INSTANCE_PRINCIPAL
NOSQL_HOST=ap-tokyo-1
NOSQL_COMPARTMENT=<コンパートメントの OCID>
```

作成処理の中心部分です。6.2 のハマりどころに対応しています。

```python:nosql_resource.py（抜粋）
def create(rest, args):
    ...
    # 存在しないサーバーをターゲットにしても REST はエラーにせず無視するので、先に確認する
    for target in args.target:
        if rest.get(f"/servers/{target}", ok=(200, 404)).status_code != 200:
            raise RestError(f"ターゲットのサーバー {target} はありません")

    if rest.exists(name):
        if not args.replace:
            raise RestError(f"{name} は既にあります。置き換えるには --replace を付けてください")
        # 同じ編集セッションで削除→作成すると "Bean already exists" になるので、先に削除を activate する
        delete(rest, args)

    rest.start_edit()
    try:
        # name だけでは作成できない (descriptorFileName も必要)。
        # 作成直後は providerName が未設定なので 400 の検証エラーが返るが、リソース自体は作られる。
        resp = rest.post("/noSQLSystemResources", {
            "name": name,
            "descriptorFileName": f"nosql/{name}-nosql.xml",
        }, ok=(200, 201, 400))
        if resp.status_code == 400:
            msg = str(detail(resp))
            if "ProviderName is a required value" not in msg or not rest.exists(name):
                raise RestError(f"作成に失敗しました: {msg}")

        path = rest.resource_path(name)
        rest.post(path + "/noSQLResource", {
            "providerName": args.provider,
            "databaseType": args.database_type,
            "JNDIName": jndi,
            "defaultResource": args.default_resource,
        })
        for key, value in properties.items():
            rest.post(path + "/noSQLResource/properties/properties", {"name": key, "value": value})
        for key, value in encrypted.items():
            rest.post(path + "/noSQLResource/properties/properties", {"name": key, "encryptedValue": value})

        rest.post(path, {"targets": [{"identity": ["servers", t]} for t in args.target]})
        rest.activate()
    except Exception:
        rest.cancel_edit()   # 途中で失敗したら変更を取り消す
        raise
```

使い方です。

```sh
python3 nosql_resource.py create    # .env の内容で作成
python3 nosql_resource.py show      # 表示
python3 nosql_resource.py delete    # 削除

# .env の値をその場で上書きする
python3 nosql_resource.py create --replace -p jnosql.oracle.nosql.host=us-ashburn-1
```

作成すると、ドメインの `config/nosql/personNoSqlResource-nosql.xml` に次の記述子ができます（`config.xml` には、リソース名・ターゲット・このファイルの場所だけが書かれます）。

```xml:config/nosql/personNoSqlResource-nosql.xml（抜粋）
<nosql-resource xmlns="http://xmlns.oracle.com/weblogic/nosql-resource" ...>
  <name>personNoSqlResource</name>
  <provider-name>oracle-nosql</provider-name>
  <jndi-name>nosql/personNoSqlResource</jndi-name>
  <properties>
    <property>
      <name>jnosql.document.database</name>
      <value>person_catalog</value>
    </property>
    ...
  </properties>
</nosql-resource>
```

:::note info
WebLogic Server がコンテナで動いていても、コンテナの中から Compute インスタンスのメタデータ（169.254.169.254）に届けば、インスタンス・プリンシパルが使えます。
:::

## 7. ソースを準備する

サンプル（`samples/server/examples/src/examples/javaee11/data-nosql`）の Java ソースと記述子をそのまま使い、Maven でビルドできるプロジェクトにしました。説明用の HTML や WLST のスクリプトは含めていません。

```
data-nosql/
├── pom.xml
└── src/main/
    ├── java/examples/jakartaee/nosql/
    │   ├── NoSqlApplication.java
    │   ├── PersonResource.java
    │   ├── PersonRepository.java
    │   └── Person.java
    └── webapp/WEB-INF/
        ├── web.xml
        ├── weblogic.xml
        └── beans.xml
```

| ファイル | 概要 |
|---|---|
| `pom.xml` | 依存は Jakarta Data、Jakarta NoSQL、JAX-RS、CDI の API だけ。すべて `provided`（実行時は WebLogic Server が提供） |
| `NoSqlApplication.java` | JAX-RS の入口。`@ApplicationPath("/api")` |
| `PersonResource.java` | JAX-RS のリソース（`/api/people`）。リポジトリを `@Inject` して、作成・参照・検索・削除の REST API を提供 |
| `PersonRepository.java` | Jakarta Data のリポジトリ。`CrudRepository<Person, String>` を継承し、`findByCity()` を追加 |
| `Person.java` | Jakarta NoSQL のエンティティ。`@Entity("Person")`、`@Id`、`@Column` |
| `web.xml` | リソース参照 `nosql/person`（型は `DatabaseManager`）を宣言 |
| `weblogic.xml` | `nosql/person` を NoSQL リソースの JNDI 名 `nosql/personNoSqlResource` に対応付け。コンテキストルートは `/data-nosql` |
| `beans.xml` | CDI を有効にする（`bean-discovery-mode="all"`） |

エンティティはこれだけです。

```java:Person.java
@Entity("Person")
public class Person {
    @Id
    private String id;
    @Column
    private String name;
    @Column
    private String city;
    // コンストラクタ、getter / setter
}
```

依存ライブラリは、ソースが実際に使っている API だけにしました。

```xml:pom.xml（抜粋）
<dependency>
    <groupId>jakarta.data</groupId>
    <artifactId>jakarta.data-api</artifactId>
    <version>1.0.1</version>
    <scope>provided</scope>
</dependency>
<dependency>
    <groupId>jakarta.nosql</groupId>
    <artifactId>jakarta.nosql-api</artifactId>
    <version>1.0.1</version>
    <scope>provided</scope>
</dependency>
<dependency>
    <groupId>jakarta.ws.rs</groupId>
    <artifactId>jakarta.ws.rs-api</artifactId>
    <version>4.0.0</version>
    <scope>provided</scope>
</dependency>
<dependency>
    <groupId>jakarta.enterprise</groupId>
    <artifactId>jakarta.enterprise.cdi-api</artifactId>
    <version>4.1.0</version>
    <scope>provided</scope>
</dependency>
```

## 8. ビルド＆デプロイ

### 8.1 ソース・記述子・リソースの関係

アプリケーションは、NoSQL リソースの JNDI 名を直接使いません。ローカル名 `nosql/person` を経由して対応付けます。

```
PersonRepository.java   @Repository(dataStore = "nosql/person")
        ↓
web.xml                 <resource-ref>
                          <res-ref-name>nosql/person</res-ref-name>
                          <res-type>org.eclipse.jnosql.communication.semistructured.DatabaseManager</res-type>
        ↓
weblogic.xml            <resource-description>
                          <res-ref-name>nosql/person</res-ref-name>
                          <jndi-name>nosql/personNoSqlResource</jndi-name>
        ↓
NoSQL リソース           personNoSqlResource（JNDI 名 nosql/personNoSqlResource）
        ↓
OCI NoSQL Database      ap-tokyo-1 のテーブル person_catalog
```

- `@Repository` の `dataStore` と `web.xml` の `res-ref-name` は同じ名前にします。
- `weblogic.xml` の `jndi-name` は、NoSQL リソースの JNDI 名と同じにします。リソースの JNDI 名を変えたら、ここも変えて再デプロイします。
- 接続先を変えたいときは、アプリケーションのソースや記述子には手を付けず、NoSQL リソースのプロパティだけを変えれば済みます。ただし、サンプルの README によると、デプロイ中にリソースを作り直した場合はアプリケーションを完全に再デプロイする必要があります（リソースを削除する前にはアプリケーションをアンデプロイします）。

### 8.2 ビルド

```sh
cd data-nosql
mvn clean package    # → target/data-nosql.war
```

### 8.3 REST API でデプロイ

WAR を multipart でアップロードしてデプロイします。デプロイは編集セッション（startEdit / activate）なしでできました。

```sh
# WebLogic の REST 管理 API のベース URL（管理ポート 9002）
MGMT_URL=https://localhost:9002/management/weblogic/latest

curl -s -k -u admin:<パスワード> -H Accept:application/json -H X-Requested-By:curl \
  -H "Prefer:respond-async" -X POST \
  -F 'model={"name":"data-nosql","targets":[{"identity":["servers","AdminServer"]}]}' \
  -F "sourcePath=@target/data-nosql.war" \
  "$MGMT_URL/edit/appDeployments"
```

`202 Accepted` が返り、デプロイは非同期で進みます。進み具合は次のように確認します（`state` が `STATE_COMPLETED`、`progress` が `success` なら完了）。

```sh
curl -s -k -u admin:<パスワード> -H Accept:application/json \
  "$MGMT_URL/domainRuntime/deploymentManager/deploymentProgressObjects/data-nosql?links=none" \
  | jq '{state, progress, deploymentMessages}'
```

## 9. テスト

アプリケーションの REST API（ポート 7001）で、データを作成・参照・削除します。

### 9.1 作成

```sh
# アプリケーションの REST API（PersonResource）の URL
PEOPLE_URL=http://localhost:7001/data-nosql/api/people

curl -i -X POST $PEOPLE_URL -H 'Content-Type: application/json' \
  -d '{"id":"1","name":"Mary","city":"Chicago"}'
# HTTP/1.1 201 Created
# Location: http://localhost:7001/data-nosql/api/people/1

curl -i -X POST $PEOPLE_URL -H 'Content-Type: application/json' \
  -d '{"id":"2","name":"Charlie","city":"Austin"}'
# HTTP/1.1 201 Created
```

### 9.2 参照

```sh
curl $PEOPLE_URL
# [{"city":"Austin","id":"2","name":"Charlie"},{"city":"Chicago","id":"1","name":"Mary"}]

curl $PEOPLE_URL/1
# {"city":"Chicago","id":"1","name":"Mary"}

curl "$PEOPLE_URL?city=Chicago"   # findByCity()
# [{"city":"Chicago","id":"1","name":"Mary"}]
```

Cloud Service のテーブルを OCI CLI で直接見ると、5.1 で説明した形で保存されています。

```sh
oci nosql query execute --auth instance_principal --region ap-tokyo-1 \
  --compartment-id <コンパートメントの OCID> \
  --statement "SELECT * FROM person_catalog" --query 'data.items'
```

```json
[
  {
    "content": { "_id": "1", "city": "Chicago", "entity": "Person", "name": "Mary" },
    "entity": "Person",
    "id": "Person:1"
  },
  ...
]
```

- 主キー `id` は `Person:1` の形になります（アプリケーションから見える ID は `1`）。
- `content` の中にも `_id` と `entity` が入ります。`_id` は `@Id` のフィールドで、`entity` はプロバイダーが保存時に付け足しています。1つのテーブルに複数の種類のエンティティを入れ、検索時に `entity` で絞り込むためと考えられます。
- 別のツールからテーブルに直接データを入れる場合は、この形に合わせないとアプリケーションから見えない可能性があります。

### 9.3 削除

```sh
curl -i -X DELETE $PEOPLE_URL/1   # HTTP/1.1 204 No Content
curl -i -X DELETE $PEOPLE_URL/2   # HTTP/1.1 204 No Content
curl $PEOPLE_URL                  # []
```

OCI CLI で `SELECT * FROM person_catalog` を実行しても `[]` になり、テーブルから消えたことを確認できました。

:::note info
OCI CLI の `query execute` では `SELECT count(*) ...` が「The driver or SDK being used does not support complex query」で失敗しました。件数を見るときは `SELECT *` を使います。
:::

## 10. おまけ - リモートコンソール

ここまで REST 管理 API と WLST だけで作業してきましたが、作った NoSQL リソースを画面でも見てみます。WebLogic Server 14.1.2 以降は従来の管理コンソールがなくなり、**WebLogic Remote Console** を使います。Remote Console には、デスクトップ版と、管理サーバーにデプロイして使う**ホスト版**があります。今回はホスト版を、動いているコンテナの管理サーバーにデプロイします。

### 10.1 起動中のサーバーにデプロイする

WebLogic Server には、ホスト版の WAR（`$WL_HOME/server/lib/wls-remote-console.war`）と、それをデプロイする WLST スクリプト（`$WL_HOME/server/bin/remote_console_deployment.py`）が同梱されています。スクリプトは、引数に管理サーバーの URL とユーザー名を取り、パスワードを標準入力から読みます。

ホストから `podman exec` で実行します。9002 は SSL の管理ポートなので、4.3 と同じ `WLST_PROPERTIES` を export しておきます。

```sh
export WLST_PROPERTIES="-Dweblogic.security.TrustKeyStore=CustomTrust -Dweblogic.security.CustomTrustKeyStoreFileName=/u01/oracle/user_projects/domains/base_domain/security/DemoTrust.p12 -Dweblogic.security.CustomTrustKeyStoreType=PKCS12 -Dweblogic.security.CustomTrustKeyStorePassPhrase=DemoTrustKeyStorePassPhrase"

echo '<パスワード>' | podman exec -i -e WLST_PROPERTIES weblogic \
  wlst.sh /u01/oracle/wlserver/server/bin/remote_console_deployment.py t3s://localhost:9002 admin
```

### 10.2 ブラウザでアクセスする

URL は `/rconsole` ですが、**管理ポート（9002）でアクセスします**。管理ポートが有効なドメインでは、7001 でアクセスすると 403 になり、次のメッセージが返ります。

```
Console/Management requests or requests with <require-admin-traffic> specified to 'true' can only be made through an administration channel
```

Compute インスタンスの 9002 をインターネットに開けたくないので、手元の PC から SSH のポートフォワードを使います。

```sh
ssh -L 9002:localhost:9002 opc@<Compute のパブリック IP>
```

ブラウザで `https://localhost:9002/rconsole` を開くと、サインイン画面（`/rconsole/signin/index.html`）にリダイレクトされます。証明書はデモ CA のものなので、ブラウザの警告は承知のうえで進みます。`admin` とパスワードでサインインします。

### 10.3 NoSQL リソースを確認する

NoSQL リソースは次の場所にあります。

- **Edit Tree → Services → NoSQL System Resources**: REST で作った `personNoSqlResource` が一覧に出ます。選ぶと、プロバイダー名（`oracle-nosql`）、データベースの種類（`DOCUMENT`）、JNDI 名、ターゲット、接続のプロパティ（`jnosql.oracle.nosql.deployment` など）を確認できます。ここから新しく作ったり、変えたりすることもできます。
- **Monitoring Tree**: 実行時の状態を確認できます。

<!-- TODO: スクリーンショットを貼る（Edit Tree の一覧／設定画面／Monitoring Tree） -->

Monitoring Tree で見える内容は、実行時の MBean（`NoSQLSystemResourceRuntime`）の値です。REST で取ると次のようになっていました（`MGMT_URL` は 8.3 で設定した REST 管理 API のベース URL です）。

```sh
curl -s -k -u admin:<パスワード> \
  "$MGMT_URL/domainRuntime/serverRuntimes/AdminServer/noSQLServiceRuntime/noSQLSystemResourceRuntimes?links=none"
```

```json
{
    "name": "personNoSqlResource",
    "state": "ACTIVE",
    "providerName": "oracle-nosql",
    "databaseType": "DOCUMENT",
    "descriptorFileName": "nosql/personNoSqlResource-nosql.xml",
    "activeRuntimeCount": 1,
    "successfulRuntimeCreationCount": 1,
    "failedRuntimeCreationCount": 0,
    "runtimeCloseCount": 0,
    "lastFailureMessage": null,
    "lastFailureTime": 0
}
```

`state` が `ACTIVE` で、接続の作成に1回成功し、失敗は0回です。接続の設定を間違えたときは、`failedRuntimeCreationCount` と `lastFailureMessage` を見ると原因の手がかりになります。

:::note info
実行時の MBean には JNDI 名がありません。JNDI 名を確かめるときは、Edit Tree（構成側）を見ます。
:::

## 11. まとめ

- WebLogic Server 26.1.0 では、**NoSQL System Resource** で NoSQL データベースへの接続をサーバー側に定義し、Jakarta Data のリポジトリから JNDI 経由で使えます。API、Eclipse JNoSQL、Oracle NoSQL のドライバーはサーバーが提供するので、アプリケーションはクラスと記述子だけの小さな WAR になります。
- Oracle NoSQL のプロバイダーはクラウド向けの認証方式を持っていて、今回は **インスタンス・プリンシパルで OCI NoSQL Database Cloud Service（ap-tokyo-1）に接続**し、作成・参照・検索・削除ができました。
- JNoSQL の Oracle NoSQL プロバイダーが使うテーブルは、`(id STRING, entity STRING, content JSON)` の固定の形です。テーブルを先に作る場合はこの形にします。
- NoSQL リソースは **REST 管理 API** で構成できます。パスの大文字・小文字、作成時に必要な `descriptorFileName`、作成直後の 400、同じセッションでの作り直し、存在しないターゲットの扱いなど、試してみて分かった注意点がありました。
- アプリケーションと接続先は、`web.xml` → `weblogic.xml` → NoSQL リソースの順につながっています。接続先を変えるときは、アプリケーションのコードではなくリソースのプロパティを変えます（リソースを作り直したらアプリケーションは再デプロイ）。

### NoSQL Java SDK を直接使う場合との比較

同じことを Oracle NoSQL の Java SDK（`oracle.nosql.driver`）で直接書くと、たとえば `findByCity()` に当たる処理は次のようになります。

```java
NoSQLHandleConfig config = new NoSQLHandleConfig(
        Region.AP_TOKYO_1, SignatureProvider.createWithInstancePrincipal());
config.setDefaultCompartment("<コンパートメントの OCID>");
NoSQLHandle handle = NoSQLHandleFactory.createNoSQLHandle(config);

PrepareResult prepared = handle.prepare(new PrepareRequest().setStatement(
        "DECLARE $city STRING; SELECT * FROM person p WHERE p.city = $city"));
prepared.getPreparedStatement().setVariable("$city", new StringValue("Chicago"));

List<Person> result = new ArrayList<>();
try (QueryRequest req = new QueryRequest().setPreparedStatement(prepared)) {
    do {
        for (MapValue row : handle.query(req).getResults()) {
            result.add(new Person(row.getString("id"), row.getString("name"), row.getString("city")));
        }
    } while (!req.isDone());
}
```

Jakarta Data では、これがリポジトリの1行（`List<Person> findByCity(String city);`）で済みます。両者を比べると、次のようになります。

| 観点 | Jakarta Data + JNoSQL（NoSQL リソース） | NoSQL Java SDK を直接使う |
|---|---|---|
| コード量 | リポジトリのインタフェースとエンティティだけ | ハンドルの生成、リクエストの組み立て、結果の変換を自分で書く |
| 接続・認証の設定 | サーバー側の NoSQL リソース（JNDI） | アプリケーション側（コードや設定ファイル）で持つ |
| テーブルの設計 | `(id, entity, content JSON)` の固定の形。1つのテーブルに複数のエンティティが入る | 列、型、主キー、シャードキー、子テーブルなどを自由に設計できる |
| 問い合わせ | derived query や `@Query`（JDQL）。生成される SQL は `content.<フィールド>` を参照する | SQL をそのまま書ける。索引、集計、ページングを細かく制御できる |
| Oracle NoSQL 固有の機能 | 使える範囲が限られる（TTL、条件付き書き込み、行のバージョン、読み書きのユニット数の確認など） | すべて使える |
| データベースの乗り換え | プロバイダーとプロパティを変えれば、ほかの NoSQL データベースにも移しやすい | Oracle NoSQL の API に依存する |
| アプリケーションの依存関係 | サーバーが提供するので WAR に入れなくてよい | `nosqldriver` などを自分でパッケージする |

### 見解

- **普通の CRUD と簡単な検索が中心なら、Jakarta Data が楽です。** 今回のサンプル程度なら、データアクセスのコードはほぼゼロで、接続先や認証方式（今回はインスタンス・プリンシパル）もアプリケーションの外で切り替えられます。WebLogic Server の運用に慣れた人なら、JDBC データソースと同じ感覚で扱えるのも利点です。
- **一方で、テーブルは JNoSQL の都合で決まります。** データは `content` の JSON に入るので、ほかのアプリケーションや SQL から直接使うときは `p.content.city` のように書く必要があります。検索が多い項目には、自分で JSON の索引（例: `CREATE INDEX idx_city ON person_catalog (content.city AS STRING)`）を作ることも考えたほうがよいでしょう。
- **Oracle NoSQL の性能や機能を突き詰めたいなら、SDK を直接使うほうが向いています。** 列を正規化したテーブル設計、シャードキーの工夫、TTL、条件付き書き込み、消費したユニット数の確認などは、SDK でないと扱いにくい部分です。
- 両者は排他ではありません。同じテーブルを、アプリケーションは Jakarta Data で読み書きし、バッチや分析は SDK や SQL で扱う、という使い分けもできます。その場合も、テーブルの形が JNoSQL の固定の形になることは意識しておく必要があります。
- NoSQL リソースから OCI NoSQL Database Cloud Service への接続は Oracle がサポートしていて（Oracle の開発チームに確認しました）、今回インスタンス・プリンシパルで実際に動くことも確かめました。サーバー側の設定だけで、オンプレミスの Oracle NoSQL とクラウドを切り替えられるのは大きな利点です。

## 12. 参考資料

- [Oracle WebLogic Server 26.1.0 ドキュメント](https://docs.oracle.com/en/middleware/standalone/weblogic-server/26.1.0/index.html)
- [Sample Applications and Code Examples（WebLogic Server 26.1.0）](https://docs.oracle.com/en/middleware/standalone/weblogic-server/26.1.0/intro/examples.html)
- [Oracle WebLogic Remote Console Online Help（PDF）](https://docs.oracle.com/en/middleware/fusion-middleware/weblogic-remote-console/administer/oracle-weblogic-remote-console-online-help.pdf)（NoSQL System Resources の説明あり）
- WebLogic Server 26.1.0 付属サンプル: `samples/server/examples/src/examples/javaee11/data-nosql`（`fmw_26.1.0.0.0_wls_examples` に含まれる）
- [Eclipse JNoSQL databases（GitHub）](https://github.com/eclipse-jnosql/jnosql-databases)（プロバイダーごとのプロパティは各モジュールの README）
- [Oracle NoSQL Database Java SDK（GitHub）](https://github.com/oracle/nosql-java-sdk)
- [Jakarta Data 1.0](https://jakarta.ee/specifications/data/1.0/)
- [Jakarta NoSQL 1.0](https://jakarta.ee/specifications/nosql/1.0/)
- [Oracle Container Registry](https://container-registry.oracle.com/)
