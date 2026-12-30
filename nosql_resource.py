#!/usr/bin/env python3
"""WebLogic Server の NoSQL System Resource を REST 管理 API で作成・削除・表示する。

examples/javaee11/data-nosql/configure-nosql.py (WLST) の作業を REST で行う。
環境固有の値 (接続先、リソース名、JNoSQL のプロパティ) はスクリプトと同じフォルダの .env から読む。
優先順位: コマンドラインのオプション > すでに設定されている環境変数 > .env

使い方:
    python3 nosql_resource.py show
    python3 nosql_resource.py create
    python3 nosql_resource.py delete
    python3 nosql_resource.py --env-file other.env show
    # .env の値をその場で上書きする場合
    python3 nosql_resource.py create --replace \\
        -p jnosql.oracle.nosql.deployment=ON_PREMISES \\
        -p jnosql.oracle.nosql.host=http://localhost:8080

REST のパス (WebLogic 26.1.0 で確認):
    /management/weblogic/latest/edit/noSQLSystemResources/{name}
        noSQLResource                        providerName, databaseType, JNDIName, defaultResource
        noSQLResource/properties/properties  name, value | encryptedValue
"""

import argparse
import getpass
import os
import sys

import requests
from requests.adapters import HTTPAdapter

DEFAULT_ENV_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")

# .env の変数 → JNoSQL のプロパティ名 (値が空ならそのプロパティは登録しない)
PROPERTY_ENV = [
    ("NOSQL_DATABASE", "jnosql.document.database"),
    ("NOSQL_DEPLOYMENT", "jnosql.oracle.nosql.deployment"),
    ("NOSQL_HOST", "jnosql.oracle.nosql.host"),
    ("NOSQL_COMPARTMENT", "jnosql.oracle.nosql.compartment"),
    ("NOSQL_TABLE_READ_LIMIT", "jnosql.oracle.nosql.table.read.limit"),
    ("NOSQL_TABLE_WRITE_LIMIT", "jnosql.oracle.nosql.table.write.limit"),
    ("NOSQL_TABLE_STORAGE_GB", "jnosql.oracle.nosql.table.storage.gb"),
]


def load_env(path):
    """KEY=VALUE 形式のファイルを読み、まだ設定されていない環境変数だけを設定する。"""
    if not os.path.exists(path):
        return False
    with open(path, encoding="utf-8") as f:
        for lineno, line in enumerate(f, 1):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if "=" not in line:
                raise SystemExit(f"{path}:{lineno}: KEY=VALUE 形式ではありません: {line}")
            key, value = line.split("=", 1)
            key, value = key.strip(), value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1]
            os.environ.setdefault(key, value)
    return True


def env(name, default=""):
    return os.environ.get(name, default).strip()


def default_properties():
    return {prop: env(var) for var, prop in PROPERTY_ENV if env(var)}


class NoHostnameCheckAdapter(HTTPAdapter):
    """証明書チェーンは検証し、ホスト名の一致だけは確認しない。

    WebLogic のデモ証明書は CN がコンテナ ID なので、localhost で接続すると
    ホスト名が一致しない。検証用環境向け。
    """

    def init_poolmanager(self, *args, **kwargs):
        kwargs["assert_hostname"] = False
        super().init_poolmanager(*args, **kwargs)


class RestError(Exception):
    pass


class WebLogicRest:
    def __init__(self, base_url, user, password, verify, check_hostname):
        self.base = base_url.rstrip("/") + "/management/weblogic/latest"
        self.edit = self.base + "/edit"
        self.session = requests.Session()
        self.session.auth = (user, password)
        self.session.verify = verify
        self.session.headers.update({
            "Accept": "application/json",
            "Content-Type": "application/json",
            "X-Requested-By": "nosql_resource.py",
        })
        if verify is not False and not check_hostname:
            self.session.mount("https://", NoHostnameCheckAdapter())

    def request(self, method, path, json=None, ok=(200, 201)):
        resp = self.session.request(method, self.edit + path, json=json, timeout=300)
        if resp.status_code not in ok:
            raise RestError(f"{method} {path} -> {resp.status_code}: {detail(resp)}")
        return resp

    def get(self, path, ok=(200,)):
        return self.request("GET", path, ok=ok)

    def post(self, path, body, ok=(200, 201)):
        return self.request("POST", path, json=body, ok=ok)

    def delete(self, path):
        return self.request("DELETE", path, ok=(200, 204))

    # --- change manager ---
    def start_edit(self):
        self.post("/changeManager/startEdit", {})

    def activate(self):
        self.post("/changeManager/activate", {})

    def cancel_edit(self):
        try:
            self.post("/changeManager/cancelEdit", {})
        except Exception as e:  # 後片付けなので失敗しても続行
            print(f"warning: cancelEdit に失敗しました: {e}", file=sys.stderr)

    # --- NoSQL resource ---
    def resource_path(self, name):
        return f"/noSQLSystemResources/{name}"

    def exists(self, name):
        return self.get(self.resource_path(name), ok=(200, 404)).status_code == 200


def detail(resp):
    try:
        body = resp.json()
    except ValueError:
        return resp.text[:500]
    return body.get("detail") or body


def parse_properties(items):
    props = {}
    for item in items or []:
        if "=" not in item:
            raise SystemExit(f"プロパティは key=value 形式で指定してください: {item}")
        key, value = item.split("=", 1)
        props[key.strip()] = value
    return props


def create(rest, args):
    name = args.name
    jndi = args.jndi or f"nosql/{name}"
    properties = default_properties()
    properties.update(parse_properties(args.property))
    encrypted = parse_properties(args.encrypted_property)
    for key in encrypted:
        properties.pop(key, None)

    # 存在しないサーバーをターゲットにしても REST はエラーにせず無視するので、先に確認する
    for target in args.target:
        if rest.get(f"/servers/{target}", ok=(200, 404)).status_code != 200:
            raise RestError(f"ターゲットのサーバー {target} はありません")

    if rest.exists(name):
        if not args.replace:
            raise RestError(f"{name} は既にあります。置き換えるには --replace を付けてください")
        # 同じ編集セッションで削除→作成すると、古い記述子 (プロパティ) が activate まで残り
        # "Bean already exists" になる。先に削除を activate してから作り直す。
        print(f"既存の {name} を削除します")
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
        rest.cancel_edit()
        raise

    print(f"作成しました: {name} (JNDI: {jndi}, targets: {', '.join(args.target)})")
    show(rest, args)


def delete(rest, args):
    name = args.name
    rest.start_edit()
    try:
        if not rest.exists(name):
            raise RestError(f"{name} はありません")
        rest.delete(rest.resource_path(name))
        rest.activate()
    except Exception:
        rest.cancel_edit()
        raise
    print(f"削除しました: {name}")


def show(rest, args):
    items = rest.get("/noSQLSystemResources?links=none").json()["items"]
    names = [i["name"] for i in items]
    if args.name not in names:
        print(f"{args.name} はありません (NoSQL System Resources: {names or 'なし'})")
        return
    path = rest.resource_path(args.name)
    res = rest.get(path + "?links=none").json()
    nosql = rest.get(path + "/noSQLResource?links=none").json()
    props = rest.get(path + "/noSQLResource/properties/properties?links=none").json()["items"]

    print(f"name:            {res['name']}")
    print(f"targets:         {', '.join(t['identity'][-1] for t in res.get('targets', [])) or '-'}")
    print(f"descriptor:      {res.get('descriptorFileName')}")
    print(f"providerName:    {nosql.get('providerName')}")
    print(f"databaseType:    {nosql.get('databaseType')}")
    print(f"JNDIName:        {nosql.get('JNDIName')}")
    print(f"defaultResource: {nosql.get('defaultResource')}")
    print("properties:")
    for p in props:
        value = "(encrypted)" if p.get("encryptedValue") else p.get("value")
        print(f"  {p['name']} = {value}")


def main():
    # 引数の既定値に .env を使うので、--env-file だけ先に読む
    pre = argparse.ArgumentParser(add_help=False)
    pre.add_argument("--env-file", default=DEFAULT_ENV_FILE)
    env_file = pre.parse_known_args()[0].env_file
    if not load_env(env_file) and env_file != DEFAULT_ENV_FILE:
        raise SystemExit(f"error: {env_file} がありません")

    parser = argparse.ArgumentParser(description="WebLogic NoSQL System Resource を REST API で作成・削除・表示する",
                                     parents=[pre])
    parser.add_argument("action", choices=["create", "delete", "show"])
    parser.add_argument("--url", default=env("WLS_ADMIN_URL", "https://localhost:9002"),
                        help="管理サーバーの URL (既定: $WLS_ADMIN_URL)")
    parser.add_argument("--user", default=env("WLS_ADMIN_USER", "admin"), help="既定: $WLS_ADMIN_USER")
    parser.add_argument("--name", default=env("NOSQL_RESOURCE_NAME"), help="リソース名 (既定: $NOSQL_RESOURCE_NAME)")
    parser.add_argument("--jndi", default=env("NOSQL_JNDI_NAME") or None,
                        help="JNDI 名 (既定: $NOSQL_JNDI_NAME、空なら nosql/<name>)")
    parser.add_argument("--provider", default=env("NOSQL_PROVIDER", "oracle-nosql"), help="既定: $NOSQL_PROVIDER")
    parser.add_argument("--database-type", default=env("NOSQL_DATABASE_TYPE", "DOCUMENT"),
                        help="既定: $NOSQL_DATABASE_TYPE")
    parser.add_argument("--default-resource", action="store_true",
                        help="dataStore を指定しない Jakarta Data リポジトリの既定リソースにする")
    parser.add_argument("-p", "--property", action="append", metavar="KEY=VALUE",
                        help="プロパティ (複数可、既定値を上書き)")
    parser.add_argument("-e", "--encrypted-property", action="append", metavar="KEY=VALUE",
                        help="暗号化して保存するプロパティ (password, private.key など)")
    parser.add_argument("--target", action="append",
                        help="ターゲットのサーバー名 (複数可、既定: $NOSQL_TARGETS のカンマ区切り)")
    parser.add_argument("--replace", action="store_true", help="同名のリソースがあれば削除して作り直す")
    tls = parser.add_argument_group("TLS")
    tls.add_argument("--ca-cert", help="信頼する CA 証明書 (PEM)。ドメインの democacert.der を PEM にしたもの")
    tls.add_argument("--no-hostname-check", action="store_true",
                     help="証明書チェーンは検証し、ホスト名の一致は確認しない")
    tls.add_argument("--insecure", action="store_true", default=env("WLS_INSECURE").lower() == "true",
                     help="証明書を一切検証しない (検証用。既定: $WLS_INSECURE)")
    args = parser.parse_args()
    args.target = args.target or [t.strip() for t in env("NOSQL_TARGETS", "AdminServer").split(",") if t.strip()]
    if not args.name:
        parser.error("リソース名がありません (.env の NOSQL_RESOURCE_NAME か --name で指定)")

    password = env("WLS_ADMIN_PASSWORD") or getpass.getpass(f"{args.user} のパスワード: ")
    if args.insecure and not args.ca_cert:  # --ca-cert を指定したら .env の WLS_INSECURE より優先
        import urllib3
        urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
        verify = False
    else:
        verify = args.ca_cert or True

    rest = WebLogicRest(args.url, args.user, password, verify, check_hostname=not args.no_hostname_check)
    try:
        {"create": create, "delete": delete, "show": show}[args.action](rest, args)
    except (RestError, requests.RequestException) as e:
        print(f"error: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
