# Jakarta Data & Jakarta NoSQL on WebLogic Server 26

WebLogic Server 26.1.0 で新しく加わった **NoSQL System Resource** を使い、Jakarta Data のアプリケーションから **OCI NoSQL Database Cloud Service** を読み書きするサンプルです。

WebLogic Server 26.1.0 に付属するサンプル（`examples/javaee11/data-nosql`）をもとに、次のように変えています。

- オンプレミスの Oracle NoSQL ではなく、OCI NoSQL Database Cloud Service に**インスタンス・プリンシパル**で接続する
- NoSQL リソースの構成を、WLST ではなく **REST 管理 API**（Python スクリプト）で行う
- アプリケーションを Jakarta Data + JAX-RS だけの **Maven プロジェクト**にする

手順の詳しい説明は Qiita の記事（[qiita/qiita.md](qiita/qiita.md)）にあります。

## 構成

```
.
├── data-nosql/              アプリケーション（Maven プロジェクト）
│   ├── pom.xml
│   └── src/main/
│       ├── java/examples/jakartaee/nosql/
│       │   ├── NoSqlApplication.java   JAX-RS のアプリケーション（/api）
│       │   ├── Person.java             エンティティ（@Entity("Person")）
│       │   ├── PersonRepository.java   Jakarta Data のリポジトリ
│       │   └── PersonResource.java     REST API（/api/people）
│       └── webapp/WEB-INF/
│           ├── beans.xml
│           ├── web.xml                 resource-ref（nosql/person）
│           └── weblogic.xml            JNDI 名への対応付け
├── nosql_resource.py        NoSQL リソースを REST 管理 API で作成・削除・表示する
├── .env.example             nosql_resource.py が読む設定のひな形
├── weblogic/
│   ├── start.sh             WebLogic Server のコンテナを podman で起動する
│   └── domain.properteis.example   管理ユーザーの設定のひな形
└── qiita/qiita.md           解説記事
```

## 動作を確認した環境

| 項目 | バージョン・設定 |
|---|---|
| WebLogic Server | 26.1.0（`container-registry.oracle.com/middleware/weblogic:26.1.0.0-generic-jdk21-ol8`） |
| コンテナ | podman（OCI Compute 上、Oracle Linux 8） |
| データベース | OCI NoSQL Database Cloud Service（ap-tokyo-1） |
| 認証 | インスタンス・プリンシパル |
| ビルド | JDK 25、Maven 3.9.6（`release` は 21） |
| スクリプト | Python 3、requests |
| テーブル作成 | OCI CLI |

## 手順の概要

### 1. WebLogic Server を起動する

[Oracle Container Registry](https://container-registry.oracle.com/) でライセンスに同意し、ログインしてからコンテナを起動します。

```sh
podman login container-registry.oracle.com

cd weblogic
cp domain.properteis.example domain.properties   # password を書き換える
./start.sh
```

管理ポート（9002、SSL）が有効になります。アプリケーションは 7001 で動きます。

### 2. テーブルを作る

JNoSQL の Oracle NoSQL プロバイダーが使うテーブルは、次の形に決まっています。

```sql
CREATE TABLE IF NOT EXISTS person_catalog (id STRING, entity STRING, content JSON, PRIMARY KEY (id))
```

```sh
oci nosql table create --auth instance_principal --region ap-tokyo-1 \
  --compartment-id <コンパートメントの OCID> --name person_catalog \
  --ddl-statement "CREATE TABLE IF NOT EXISTS person_catalog (id STRING, entity STRING, content JSON, PRIMARY KEY (id))" \
  --table-limits '{"capacityMode":"ON_DEMAND","maxStorageInGBs":1,"maxReadUnits":0,"maxWriteUnits":0}' \
  --wait-for-state SUCCEEDED
```

Compute インスタンスがインスタンス・プリンシパルでこのテーブルを使えるように、動的グループと IAM ポリシーを設定しておきます。

### 3. NoSQL リソースを作る

```sh
cp .env.example .env    # <...> の部分を自分の環境の値に書き換える
pip install requests
python3 nosql_resource.py create
python3 nosql_resource.py show
```

既定の設定では、次のリソースが作られます。

| 項目 | 値 |
|---|---|
| リソース名 | `personNoSqlResource` |
| JNDI 名 | `nosql/personNoSqlResource` |
| プロバイダー | `oracle-nosql`（DOCUMENT） |
| `jnosql.document.database` | `person_catalog` |
| `jnosql.oracle.nosql.deployment` | `CLOUD_INSTANCE_PRINCIPAL` |
| `jnosql.oracle.nosql.host` | リージョン ID（例: `ap-tokyo-1`） |
| `jnosql.oracle.nosql.compartment` | コンパートメントの OCID |
| ターゲット | `AdminServer` |

作り直すときは `create --replace`、削除するときは `delete` を使います。オプションは `python3 nosql_resource.py --help` で確認できます。

### 4. ビルドしてデプロイする

```sh
cd data-nosql
mvn clean package

MGMT_URL=https://localhost:9002/management/weblogic/latest
curl -s -k -u admin:<パスワード> -H Accept:application/json -H X-Requested-By:curl \
  -H "Prefer:respond-async" -X POST \
  -F 'model={"name":"data-nosql","targets":[{"identity":["servers","AdminServer"]}]}' \
  -F "sourcePath=@target/data-nosql.war" \
  "$MGMT_URL/edit/appDeployments"
```

### 5. 試す

```sh
PEOPLE_URL=http://localhost:7001/data-nosql/api/people

curl -X POST $PEOPLE_URL -H 'Content-Type: application/json' -d '{"id":"1","name":"Mary","city":"Chicago"}'
curl $PEOPLE_URL                    # 一覧
curl $PEOPLE_URL/1                  # 1件
curl "$PEOPLE_URL?city=Chicago"     # findByCity()
curl -X DELETE $PEOPLE_URL/1        # 削除
```

## アプリケーションと NoSQL リソースのつながり

```
PersonRepository.java   @Repository(dataStore = "nosql/person")
        ↓
web.xml                 resource-ref: nosql/person
        ↓
weblogic.xml            nosql/person → nosql/personNoSqlResource
        ↓
NoSQL リソース           personNoSqlResource
        ↓
OCI NoSQL Database      person_catalog
```

接続先や認証方式はアプリケーションではなく NoSQL リソースで持つので、リソースのプロパティを変えれば、アプリケーションを変えずにオンプレミスの Oracle NoSQL にも向けられます。

## 注意

- `.env` と `weblogic/domain.properties` にはパスワードが入るので、コミットしないでください（`.gitignore` で除外しています）。
- テーブルは ON_DEMAND（読み書きした量とストレージに課金）で作ります。テーブルが無いまま NoSQL リソースを使うと、JNoSQL が PROVISIONED（確保した容量に時間課金）で作ってしまうので、先に作っておいてください。使い終わったら `oci nosql table delete` で削除してください。
- 管理ポートの証明書はドメインのデモ CA が発行したものです。`nosql_resource.py` は `.env` の `WLS_INSECURE=true` で証明書を検証せずに接続します。検証する場合は `--ca-cert` を使います。

## 参考資料

- [Oracle WebLogic Server 26.1.0 ドキュメント](https://docs.oracle.com/en/middleware/standalone/weblogic-server/26.1.0/index.html)
- [Sample Applications and Code Examples（WebLogic Server 26.1.0）](https://docs.oracle.com/en/middleware/standalone/weblogic-server/26.1.0/intro/examples.html)
- [Eclipse JNoSQL databases](https://github.com/eclipse-jnosql/jnosql-databases)
- [Jakarta Data 1.0](https://jakarta.ee/specifications/data/1.0/)
- [Jakarta NoSQL 1.0](https://jakarta.ee/specifications/nosql/1.0/)
