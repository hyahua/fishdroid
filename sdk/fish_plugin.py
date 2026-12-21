"""Plugin SDK. Use the CLI to include these helpers in the worker's main.py."""


def command(key, **args):
    return {"op":"command", "key":key, "args":args}


def call(alias, **args):
    return {"op":"call", "key":alias, "args":args}


def request(key, **args):
    return {"op":"request", "key":key, "args":args}


def signal(key, value=None):
    return {"op":"signal", "key":key, "value":value}


def wait_signal(plugin, key, timeout=30):
    return {"op":"await_signal", "plugin":plugin, "key":key, "timeout":timeout}


def wait(seconds):
    return {"op":"wait", "seconds":seconds}


def choose(key, equals, yes, no=()):
    return {"op":"branch", "key":key, "equals":equals, "then":list(yes), "else":list(no)}


def workflow(*steps):
    return {"steps":list(steps)}


def supports(ctx, **versions):
    return all(ctx.get("api_versions", {}).get(k, 0)>=v for k,v in versions.items())


class Storage:
    """Use inside task.py with a plugin-owned data directory."""
    def __init__(self, directory):
        import sqlite3
        from pathlib import Path
        self.db=sqlite3.connect(Path(directory)/"store.db", timeout=2)
        self.db.execute("CREATE TABLE IF NOT EXISTS cache(k TEXT PRIMARY KEY,v TEXT,expires REAL)")

    def migrate(self, versions):
        current=self.db.execute("PRAGMA user_version").fetchone()[0]
        if current>len(versions):
            raise ValueError("The local database needs a newer plugin")
        for idx, upgrade in enumerate(versions[current:], current+1):
            with self.db:
                self.db.execute("BEGIN IMMEDIATE")
                upgrade(self.db)
                self.db.execute("PRAGMA user_version="+str(idx))

    def cache(self, key, value, ttl=300):
        import time, json
        with self.db:
            self.db.execute("DELETE FROM cache WHERE expires<=?",(time.time(),))
            self.db.execute("INSERT OR REPLACE INTO cache VALUES (?,?,?)",
                            (key,json.dumps(value,allow_nan=False),time.time()+ttl))

    def get(self, key, default=None):
        import time, json
        row=self.db.execute("SELECT v FROM cache WHERE k=? AND expires>?",(key,time.time())).fetchone()
        return json.loads(row[0]) if row else default

    def close(self):
        self.db.close()
