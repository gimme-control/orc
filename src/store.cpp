#include "orc.hpp"
#include <sqlite3.h>

namespace orc {
namespace {
class DB {
  sqlite3 *db = nullptr;

public:
  explicit DB(string path = ":memory:") {
    if (sqlite3_open(path.c_str(), &db) != SQLITE_OK) {
      string msg = sqlite3_errmsg(db);
      sqlite3_close(db);
      fail(msg);
    }
    sqlite3_busy_timeout(db, 10000);
  }
  DB(const DB &) = delete;
  ~DB() { sqlite3_close(db); }
  void enable_wal() {
    // SQLite can return BUSY immediately during the journal-mode transition.
    const auto until = std::chrono::steady_clock::now() + 10s;
    sqlite3_busy_timeout(db, 200);
    for (;;) {
      try {
        require(query("PRAGMA journal_mode=WAL").front().at("journal_mode") == "wal",
                "WAL unavailable");
        break;
      } catch (const std::runtime_error &) {
        if (sqlite3_errcode(db) != SQLITE_BUSY || std::chrono::steady_clock::now() >= until)
          throw;
        std::this_thread::sleep_for(20ms);
      }
    }
    sqlite3_busy_timeout(db, 10000);
  }
  void script(const char *sql) {
    if (sqlite3_exec(db, sql, nullptr, nullptr, nullptr) != SQLITE_OK)
      fail(sqlite3_errmsg(db));
  }
  Rows query(const string &sql, const Row &values = {}) {
    sqlite3_stmt *stmt = nullptr;
    if (sqlite3_prepare_v2(db, sql.c_str(), -1, &stmt, nullptr) != SQLITE_OK)
      fail(sqlite3_errmsg(db));
    std::unique_ptr<sqlite3_stmt, decltype(&sqlite3_finalize)> guard(stmt, sqlite3_finalize);
    for (int i = 1; i <= sqlite3_bind_parameter_count(stmt); ++i) {
      auto &value = values.at(sqlite3_bind_parameter_name(stmt, i) + 1);
      bool blob = std::string_view(sqlite3_bind_parameter_name(stmt, i)) == ":binary";
      auto rc = blob ? sqlite3_bind_blob(stmt, i, value.data(), int(value.size()), SQLITE_STATIC)
                     : sqlite3_bind_text(stmt, i, value.data(), int(value.size()), SQLITE_STATIC);
      if (rc != SQLITE_OK)
        fail("binding failed");
    }
    Rows rows;
    for (;;) {
      int rc = sqlite3_step(stmt);
      if (rc == SQLITE_DONE)
        return rows;
      if (rc != SQLITE_ROW)
        fail(sqlite3_errmsg(db));
      Row row;
      for (int i = 0; i < sqlite3_column_count(stmt); ++i) {
        auto data = reinterpret_cast<const char *>(sqlite3_column_text(stmt, i));
        row[sqlite3_column_name(stmt, i)] = data ? string(data, sqlite3_column_bytes(stmt, i)) : "";
      }
      rows.push_back(std::move(row));
    }
  }
};
DB &codec() {
  thread_local DB db;
  return db;
}
const char *schema = R"SQL(
CREATE TABLE IF NOT EXISTS projects(name TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS workers(
 name TEXT, project TEXT, agent TEXT, tags TEXT, slots INTEGER, host TEXT,
 interactive INTEGER, seen INTEGER, PRIMARY KEY(project,name));
CREATE TABLE IF NOT EXISTS tasks(
 id INTEGER PRIMARY KEY,project TEXT NOT NULL REFERENCES projects(name),
 private INTEGER,prompt TEXT NOT NULL,agent TEXT NOT NULL,tags TEXT NOT NULL,base TEXT NOT NULL,
 status TEXT DEFAULT 'queued',memo TEXT DEFAULT '',explicit INTEGER DEFAULT 0,current INTEGER,created INTEGER DEFAULT(CAST(strftime('%s','now') AS INTEGER)),
 policy TEXT NOT NULL DEFAULT 'auto', submitted TEXT);
CREATE INDEX IF NOT EXISTS queue ON tasks(project,agent,status,id);
CREATE TABLE IF NOT EXISTS runs(
 id INTEGER PRIMARY KEY,task INTEGER REFERENCES tasks(id),worker TEXT,host TEXT,
 interactive INTEGER,branch TEXT,session TEXT,mail TEXT UNIQUE,token TEXT UNIQUE,status TEXT,
 started INTEGER DEFAULT(CAST(strftime('%s','now') AS INTEGER)),expires INTEGER,finished INTEGER,detail TEXT DEFAULT '', actual_base TEXT);
CREATE INDEX IF NOT EXISTS lease ON runs(status,expires);
CREATE INDEX IF NOT EXISTS capacity ON runs(worker,status);
CREATE INDEX IF NOT EXISTS attempts ON runs(task,id);
CREATE TABLE IF NOT EXISTS messages(
 id INTEGER PRIMARY KEY,task INTEGER REFERENCES tasks(id),sender TEXT,body TEXT,created INTEGER DEFAULT(CAST(strftime('%s','now') AS INTEGER)));
CREATE INDEX IF NOT EXISTS thread ON messages(task,id);
CREATE TABLE IF NOT EXISTS logs(
 id INTEGER PRIMARY KEY,run INTEGER REFERENCES runs(id),chunk TEXT,offset INTEGER,UNIQUE(run,offset));
CREATE INDEX IF NOT EXISTS log_page ON logs(run,id);

)SQL";

const string continues = "char(10)||char(10)||'---'||char(10)||'This continues earlier job '"; // see follow_up()
// v3 keeps historical hexadecimal log rows intact and stores new output as BLOBs.
void migrate(DB &db) {
  db.script("BEGIN IMMEDIATE");
  auto v = db.query("PRAGMA user_version").front().at("user_version");
  if (v == "0") {
    require(db.query("SELECT 1 FROM sqlite_schema WHERE type='table' LIMIT 1").empty(),
            "refusing to initialize nonempty unversioned database");
    db.script(schema);
    db.script(R"SQL(
      CREATE TABLE events(id INTEGER PRIMARY KEY, task INTEGER REFERENCES tasks(id),
        run INTEGER, kind TEXT NOT NULL, created INTEGER DEFAULT (strftime('%s','now')));
      CREATE INDEX event_page ON events(task,id);
      CREATE TABLE requests(project TEXT, request_id TEXT, task INTEGER REFERENCES tasks(id),
        original_base TEXT, PRIMARY KEY(project,request_id));
      CREATE TRIGGER created_task AFTER INSERT ON tasks BEGIN
        INSERT INTO events(task,kind) VALUES(NEW.id,NEW.status);
      END;
      CREATE TRIGGER changed_task AFTER UPDATE OF status ON tasks
      WHEN OLD.status != NEW.status BEGIN
        INSERT INTO events(task,run,kind) VALUES(NEW.id,NEW.current,NEW.status);
      END;
      CREATE TRIGGER changed_base AFTER UPDATE OF base ON tasks BEGIN
        INSERT INTO events(task,run,kind) VALUES(NEW.id,NEW.current,'base '||NEW.base);
      END;
      PRAGMA user_version=3;
    )SQL");
  } else
    require(v == "3", "unsupported database version " + v);
  // Older v3 programs ignore this column, so going back to one stays safe.
  if (db.query("SELECT 1 FROM pragma_table_info('tasks') WHERE name='model'").empty())
    db.script("ALTER TABLE tasks ADD COLUMN model TEXT NOT NULL DEFAULT ''");
  // The job that this one continues. Before, only the text for the agent said so.
  if (db.query("SELECT 1 FROM pragma_table_info('tasks') WHERE name='parent'").empty())
    db.script(("ALTER TABLE tasks ADD COLUMN parent INTEGER;"
               "UPDATE tasks SET parent=(SELECT p.id FROM tasks p WHERE p.project=tasks.project AND p.id<tasks.id AND "
               "p.id=CAST(substr(tasks.prompt,instr(tasks.prompt," + continues + ")+length(" + continues + ")) AS INTEGER)) "
               "WHERE instr(prompt," + continues + ")").c_str());
  // AUTO: the agent does not stop for approvals. SAY and ONTO: what to tell it, and which commit
  // to merge into its branch first, when its session is opened again.
  if (db.query("SELECT 1 FROM pragma_table_info('tasks') WHERE name='onto'").empty())
    db.script("ALTER TABLE tasks ADD COLUMN auto INTEGER NOT NULL DEFAULT 0;"
              "ALTER TABLE tasks ADD COLUMN say TEXT NOT NULL DEFAULT '';"
              "ALTER TABLE tasks ADD COLUMN onto TEXT NOT NULL DEFAULT ''");
  // Whose turn it is in a session, what it is about, and since when it is yours.
  if (db.query("SELECT 1 FROM pragma_table_info('runs') WHERE name='turned'").empty())
    db.script("ALTER TABLE runs ADD COLUMN turn TEXT NOT NULL DEFAULT '';"
              "ALTER TABLE runs ADD COLUMN topic TEXT NOT NULL DEFAULT '';"
              "ALTER TABLE runs ADD COLUMN turned INTEGER");
  // 0 for a chat in the project folder itself. Its run has no branch.
  if (db.query("SELECT 1 FROM pragma_table_info('tasks') WHERE name='worktree'").empty())
    db.script("ALTER TABLE tasks ADD COLUMN worktree INTEGER NOT NULL DEFAULT 1");
  // Projects that share a database can each have a worker of the same name.
  if (db.query("SELECT 1 FROM pragma_table_info('workers') WHERE name='project' AND pk").empty()) {
    db.script("ALTER TABLE workers RENAME TO old_workers");
    db.script(schema);
    db.script("INSERT INTO workers SELECT * FROM old_workers; DROP TABLE old_workers");
  }
  db.script(R"SQL(
    CREATE TABLE IF NOT EXISTS titles(task INTEGER PRIMARY KEY REFERENCES tasks(id), title TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS meters(run INTEGER PRIMARY KEY REFERENCES runs(id),
      input_tokens INTEGER, output_tokens INTEGER, prior_seconds INTEGER DEFAULT 0);
    CREATE INDEX IF NOT EXISTS task_history ON tasks(project,id);
    CREATE INDEX IF NOT EXISTS queued_tasks ON tasks(project,id) WHERE status='queued';
    CREATE INDEX IF NOT EXISTS inbox_order ON tasks(project,(status='blocked') DESC,
      (status='review') DESC,id DESC) WHERE memo!='';
    CREATE INDEX IF NOT EXISTS recent_failures ON runs(worker,finished) WHERE status='failed';
    COMMIT;
  )SQL");
}

DB &database() {
  thread_local auto db = [] {
    fs::create_directories(home);
    auto d = std::make_unique<DB>((home / "orc.sqlite3").string());
    d->enable_wal();
    d->script("PRAGMA foreign_keys=ON;");
    // Only skip the writer lock for an already current installation. All
    // migration decisions are made after BEGIN IMMEDIATE in migrate().
    // Everything migrate() adds must be checked here, or existing databases never get it.
    if (d->query("SELECT 1 FROM pragma_user_version WHERE user_version=3 AND "
                 "(SELECT count(*) FROM sqlite_schema WHERE type='table' AND name IN ('titles','meters'))=2 AND "
                 "(SELECT count(*) FROM sqlite_schema WHERE type='index' AND name IN "
                 "('task_history','queued_tasks','inbox_order','recent_failures'))=4 AND "
                 "EXISTS(SELECT 1 FROM pragma_table_info('tasks') WHERE name='parent') AND "
                 "EXISTS(SELECT 1 FROM pragma_table_info('tasks') WHERE name='onto') AND "
                 "EXISTS(SELECT 1 FROM pragma_table_info('tasks') WHERE name='worktree') AND "
                 "EXISTS(SELECT 1 FROM pragma_table_info('runs') WHERE name='turned') AND "
                 "EXISTS(SELECT 1 FROM pragma_table_info('workers') WHERE name='project' AND pk)").empty())
      migrate(*d);
    return d;
  }();
  return *db;
}
} // namespace
string quote(const string &s) {
  string out = "\"";
  out.reserve(s.size() + 2);
  for (unsigned char c : s) {
    if (c == '"' || c == '\\')
      out += '\\';
    if (c < 32)
      out += "\\u00" + hex(string(1, char(c)));
    else
      out += char(c);
  }
  return out + '"';
}
namespace {
void tags(const string &s) {
  if (s.empty())
    return;
  size_t i = 0;
  while (true) {
    auto end = s.find(',', i);
    name(s.substr(i, end - i));
    if (end == string::npos)
      return;
    i = end + 1;
  }
}
// Passed on to the agent's own --model, so it must not look like another option.
// Whether the model exists is for the agent to say.
void model(const string &s) {
  require(s.empty() || (s.size() <= 128 && std::isalnum(static_cast<unsigned char>(s.front())) &&
                        s.find_first_not_of("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
                                            "._:/@[]-") == string::npos),
          "invalid model: " + s);
}
const string now = "CAST(strftime('%s','now') AS INTEGER)";
const string view =
    R"SQL(SELECT t.id,t.project,t.prompt,t.status,t.memo,t.agent,t.tags,t.base,t.created,t.policy,t.submitted,t.model,t.parent,t.auto,t.worktree,
 r.id AS run,r.worker,r.branch,r.host,r.session,r.interactive,r.detail,r.status AS run_status,r.turn,r.topic,r.turned,
 (SELECT title FROM titles WHERE task=t.id) AS title
 FROM tasks t LEFT JOIN runs r ON r.id=t.current )SQL";
const string silent = "No contact with the worker. The job may still be running there and "
                      "reports back by itself. A retry replaces it.";
void expire(DB &db) {
  // Use the exact set of expired attempts even if the second changes mid-transaction.
  auto lost = db.query(
      "UPDATE runs SET status='lost',detail='" + silent + "',"
      "finished=" + now + " WHERE status='running' AND expires<=" + now + " RETURNING task,id");
  // The task already holds the exact open question. Never reconstruct it
  // from message timestamps, which only have one-second precision.
  for (const auto &run : lost)
    db.query(
        "UPDATE tasks SET status='lost',memo=CASE WHEN memo='' "
        "THEN '" + silent + "' ELSE memo END WHERE id=:task AND current=:id AND status!='completed'",
        run);
}
// The worker of a lost attempt is back, and nothing has replaced the attempt.
// Continue where it was, including a question or a stop nobody could deliver.
void revive(DB &db, Row &p) {
  auto q = [&](const string &sql) { return db.query(sql, p); };
  auto before = q("SELECT kind,created FROM events WHERE task=:id AND run=:run "
                  "AND kind IN ('running','blocked','stopping') ORDER BY id DESC LIMIT 1");
  p["before"] = before.empty() ? "running" : before.front().at("kind");
  p["since"] = before.empty() ? "0" : before.front().at("created");
  p["silent"] = silent;
  q("UPDATE runs SET status='running',detail='',finished=NULL,"
    "expires=" + now + "+60 WHERE id=:run");
  q("UPDATE tasks SET memo=CASE WHEN memo!=:silent THEN memo WHEN :before='blocked' THEN "
    "coalesce((SELECT body FROM messages WHERE task=:id AND created>=CAST(:since AS INTEGER) "
    "ORDER BY id LIMIT 1),'') ELSE '' END, "
    "status=CASE status WHEN 'completed' THEN status WHEN 'lost' THEN :before WHEN 'queued' THEN :before "
    "ELSE 'stopping' END,policy=CASE policy WHEN 'open' THEN 'submitted' ELSE policy END WHERE id=:id");
}
// A project with this file starts its own workers. See scripts/project.sh.
fs::path launcher(const string &project) { return home / "launch" / project; }
bool launch(const string &project) {
  // The job is already saved, so a failed start must not look like a failed request.
  try {
    if (fs::is_regular_file(launcher(project)))
      require(!exec({launcher(project).string()}).code, "launcher failed");
    return true;
  } catch (const std::exception &e) {
    std::cerr << "orc: queued, but no worker started yet: " << e.what() << '\n';
    return false;
  }
}
// The agents that cannot work on this machine now, for example at a usage limit: until the
// time their job script gave, or until a job works again. Other agents on the same machine
// still make progress. The failed job is never replayed.
string cooling(DB &db, const string &project, const string &worker) {
  auto rows = db.query(R"SQL(
    SELECT DISTINCT t.agent FROM runs r JOIN tasks t ON t.id=r.task
    WHERE r.worker=:worker AND r.status='failed' AND t.project=:project
    AND r.finished>)SQL" + now + R"SQL(-691200
    AND r.detail LIKE 'exit %, held until %'
    AND strftime('%Y-%m-%d %H:%M','now')<substr(r.detail,instr(r.detail,', held until ')+13,16)
    AND NOT EXISTS(SELECT 1 FROM runs s JOIN tasks o ON o.id=s.task
      WHERE s.worker=r.worker AND o.project=t.project AND o.agent=t.agent AND s.interactive=0
      AND s.status IN ('completed','review') AND s.started>=r.finished)
    ORDER BY t.agent)SQL", {{"worker", worker}, {"project", project}});
  string agents;
  for (const auto &r : rows)
    agents += (agents.empty() ? "" : ",") + r.at("agent");
  return agents;
}

const string fresh_worker =
    "SELECT 1 FROM workers WHERE name=:worker AND project=:project AND slots=:slots "
    "AND agent=:agent AND tags=:tags AND interactive=:interactive AND host=:host "
    "AND seen>" + now + "-10";
const string queued_work =
    "SELECT 1 FROM tasks INDEXED BY queued_tasks WHERE project=:project AND status='queued' LIMIT 1";

Rows claim(DB &db, Row &p, bool idle) {
  auto q = [&](const string &sql) { return db.query(sql, p); };
  name(p.at("worker"));
  require(!p.at("agent").empty(), "missing agent");
  require(p["tags"].find('@') == string::npos, "machine tags are reserved");
  tags(p.at("agent"));
  tags(p.at("tags"));
  number(p.at("slots"), 1, 128);
  if (!p["host"].empty())
    name(p.at("host"));
  number(p.at("interactive"), 0, 1);
  if (idle)
    return {};
  p.try_emplace("chats", "0");
  p.try_emplace("jobs", "1");
  // An open session mostly waits for a person, so it does not use up a slot.
  auto active = q("SELECT count(*) AS runs,count(*) FILTER(WHERE runs.interactive=0) AS jobs "
                  "FROM runs JOIN tasks ON tasks.id=runs.task "
                  "WHERE worker=:worker AND project=:project AND runs.status='running'").front();
  require(active["runs"] == "0" ||
              !q("SELECT 1 FROM workers WHERE name=:worker AND project=:project AND slots=:slots "
                 "AND agent=:agent AND tags=:tags AND interactive=:interactive AND host=:host").empty(),
          "worker name already active");
  if (number(active["jobs"], 0) >= number(p["slots"]))
    p["jobs"] = "0";
  // A fresh, unchanged registration needs no rewrite on every slot probe.
  if (q(fresh_worker).empty())
    q("INSERT OR REPLACE INTO workers "
      "VALUES(:worker,:project,:agent,:tags,:slots,:host,:interactive," + now + ")");
  if (p["jobs"] == "0" && p["chats"] == "0")
    return {};
  p["offers"] = p["tags"] + ",@" + p["worker"];
  if (q(queued_work).empty())
    return {};
  // A person who opens a session or retries a job has seen why the queue is held.
  p["cooling"] = cooling(db, p.at("project"), p.at("worker"));
  p.try_emplace("gpu_busy", "0");
  // A job that names no agent gets the first one here. Custom workers offer "default".
  const auto &offered = p.at("agent");
  p["first"] = ("," + offered + ",").find(",default,") == string::npos ? offered.substr(0, offered.find(',')) : "default";
  auto jobs = q(R"SQL(SELECT id,prompt,base,CASE agent WHEN 'default' THEN :first ELSE agent END AS chosen,tags,policy,model,current,auto,worktree,say,onto
 FROM tasks INDEXED BY queued_tasks
 WHERE project=:project AND status='queued' AND instr(','||:agent||',',','||chosen||',')>0
 AND CASE WHEN policy IN ('chat','open') THEN :chats ELSE :jobs END='1'
 AND (current IS NULL OR (SELECT worker FROM runs WHERE id=current)=:worker)
 AND (instr(','||:cooling||',',','||chosen||',')=0 OR policy='chat' OR EXISTS(SELECT 1 FROM runs WHERE task=tasks.id))
 AND (:gpu_busy!='1' OR (instr(','||tags||',',',gpu,')=0 AND instr(','||tags||',',',cuda,')=0))
 AND NOT EXISTS(SELECT 1 FROM json_each('["'||replace(tags,',','","')||'"]')
 WHERE value!='' AND instr(','||:offers||',',','||value||',')=0)
 ORDER BY id LIMIT 1)SQL");
  if (jobs.empty())
    return {};
  auto &j = jobs.front();
  if (j["policy"] == "chat" || j["policy"] == "open")
    p["interactive"] = "1";
  j["interactive"] = p["interactive"];
  p["id"] = j["id"];
  p["base"] = j["base"];
  j["agent"] = p["agent"] = j.extract("chosen").mapped();
  q("UPDATE tasks SET agent=:agent WHERE id=:id AND agent!=:agent");
  j["token"] = p["token"] = nonce();
  j["mail"] = p["mail"] = "m-" + nonce();
  if (!j["current"].empty()) {
    // The same run goes on, with its files, its branch and its conversation.
    j["run"] = p["run"] = j["current"];
    // Reattaching reuses the run id and resets started. Keep the earlier intervals.
    q("INSERT INTO meters(run,prior_seconds) SELECT id,max(0,coalesce(finished,started)-started) FROM runs WHERE id=:run "
      "ON CONFLICT(run) DO UPDATE SET prior_seconds=prior_seconds+excluded.prior_seconds");
    q("UPDATE tasks SET say='',onto='' WHERE id=:id");
    const auto run = q("UPDATE runs SET status='running',turn='',interactive=:interactive,host=:host,mail=:mail,token=:token,"
                       "detail='',finished=NULL,started=" + now + ","
                       "expires=" + now + "+60 WHERE id=:run RETURNING session,branch").front();
    j["session"] = run.at("session");
    j["branch"] = run.at("branch");
    q("UPDATE tasks SET status='running',policy=CASE policy WHEN 'open' THEN 'submitted' ELSE policy END WHERE id=:id");
    return jobs;
  }
  j["run"] = p["run"] = q(
      "INSERT INTO runs(task,worker,host,interactive,mail,token,status,expires) "
      "VALUES(:id,:worker,:host,:interactive,:mail,:token,'running'," + now + "+60) RETURNING id")
      [0]["id"];
  string label = "orc-" + p["id"] + "-" + p["run"] + "-" + nonce().substr(0, 20);
  j["session"] = p["session"] = label;
  j["branch"] = p["branch"] = j["worktree"] == "0" ? "" : "orc/" + label;
  q("UPDATE runs SET branch=:branch,session=:session,actual_base=:base WHERE id=:run");
  q("UPDATE tasks SET status='running',current=:run WHERE id=:id");
  return jobs;
}

// What a session was before it was opened again.
const string earlier =
    "coalesce((SELECT kind FROM events WHERE task=tasks.id AND run=tasks.current AND kind IN "
    "('completed','review','idle','failed','stopped') ORDER BY id DESC LIMIT 1),'stopped')";

Rows supervise(DB &db, Row &p, const string &op, const string &run_status) {
  auto q = [&](const string &sql) { return db.query(sql, p); };
  // The reply to an accepted result got lost. Repeat the reply, change nothing.
  if (run_status != "running" && run_status != "lost")
    return {{{"status", run_status}}};
  if (run_status == "lost")
    revive(db, p);
  q("UPDATE workers SET seen=" + now + " "
    "WHERE project=:project AND name=(SELECT worker FROM runs WHERE id=:run) "
    "AND seen<=" + now + "-10");
  if (!p["chunk"].empty()) {
    auto &chunk = p["chunk"];
    require(chunk.size() % 2 == 0 && chunk.find_first_not_of("0123456789abcdef") == string::npos,
            "invalid log hex");
    // SQLite offsets are 64-bit. Compare canonical decimal strings without narrowing.
    auto last = q("SELECT offset+length(CAST(chunk AS BLOB))/(CASE typeof(chunk) WHEN 'blob' THEN 1 ELSE 2 END) AS next FROM logs "
                  "WHERE run=:run ORDER BY offset DESC LIMIT 1");
    p["binary"] = decode(chunk);
    const auto &offset = p.at("offset");
    require(offset == (last.empty() ? "0" : last.front().at("next")) ||
                !q("SELECT 1 FROM logs WHERE run=:run AND offset=:offset AND CAST(offset AS "
                   "TEXT)=:offset AND (chunk=:chunk OR chunk=:binary)")
                     .empty(),
            "invalid log offset");
    q("INSERT OR IGNORE INTO logs(run,chunk,offset) VALUES(:run,:binary,:offset)");
  }
  if (op == "beat") {
    q("UPDATE runs SET expires=" + now + "+60 WHERE id=:run");
    if (p.contains("turn")) {
      require(p["turn"].empty() || p["turn"] == "working" || p["turn"] == "yours", "invalid turn");
      p["topic"] = clip(p["topic"], 200);
      q("UPDATE runs SET turned=CASE WHEN :turn='yours' AND turn!='yours' THEN " + now + " ELSE turned END,"
        "turn=:turn,topic=CASE :topic WHEN '' THEN topic ELSE :topic END WHERE id=:run");
    }
    return q(p["report"] == "1" ? "SELECT status,memo FROM tasks WHERE id=:id" : "SELECT status FROM tasks WHERE id=:id");
  }
  if (!p["input_tokens"].empty() && !p["output_tokens"].empty()) {
    number(p.at("input_tokens"), 0);
    number(p.at("output_tokens"), 0);
    q("INSERT INTO meters(run,input_tokens,output_tokens) VALUES(:run,:input_tokens,:output_tokens) "
      "ON CONFLICT(run) DO UPDATE SET input_tokens=excluded.input_tokens,output_tokens=excluded.output_tokens");
  }
  auto s = p.at("status");
  require(s == "failed" || s == "completed" || s == "review" || s == "blocked" || s == "stopped",
          "invalid outcome");
  // A chat stays until it is closed. A job that a person opened but did not change is what it was before.
  const bool opened = q("SELECT interactive FROM runs WHERE id=:run").front().at("interactive") == "1";
  if (opened)
    q("UPDATE tasks SET status=CASE WHEN status='completed' THEN status WHEN :status='failed' THEN :status "
      "WHEN policy='chat' THEN 'idle' WHEN :status='completed' THEN " + earlier + " "
      "ELSE :status END WHERE id=:id");
  else
    q("UPDATE tasks SET status=CASE WHEN status='stopping' THEN 'stopped' "
      "WHEN status='blocked' AND :status NOT IN ('failed','stopped') THEN 'blocked' ELSE :status END, "
      "memo=CASE WHEN explicit=0 OR (status='blocked' AND :status IN ('failed','stopped')) THEN :detail ELSE memo END "
      "WHERE id=:id");
  return q("UPDATE runs SET status=(SELECT status FROM tasks WHERE "
           "id=:id),detail=:detail,finished=" + now + " WHERE id=:run RETURNING status");
}

Rows assign(DB &db, Row &p, const string &project) {
  auto q = [&](const string &sql) { return db.query(sql, p); };
  if (p["private"].empty())
    p["private"] = "0";
  number(p["private"], 0, 1);
  // A job for one machine carries the tag "@machine". Only its workers offer that tag.
  auto &machine = p["machine"];
  if (machine.empty() && fs::is_regular_file(launcher(project)))
    if (const auto own = q("SELECT name FROM workers WHERE project=:project AND host='.' ORDER BY seen DESC LIMIT 1"); !own.empty())
      machine = own.front().at("name");
  const bool chat = p.at("op") == "chat";
  p["policy"] = chat ? "chat" : "submitted";
  if (chat)
    p["private"] = "1";
  if (!chat || p["auto"].empty())
    p["auto"] = "0";
  number(p["auto"], 0, 1);
  if (!chat || p["worktree"].empty())
    p["worktree"] = "1";
  number(p["worktree"], 0, 1);
  name(p.at("agent"));
  tags(p.at("tags"));
  model(p["model"]);
  if (!machine.empty()) {
    name(machine);
    const auto matches = q("SELECT host FROM workers w WHERE project=:project AND name=:machine "
               "AND (:agent='default' OR instr(','||agent||',',','||:agent||',')>0) AND NOT EXISTS("
               "SELECT 1 FROM json_each('[\"'||replace(:tags,',','\",\"')||'\"]') "
               "WHERE value!='' AND instr(','||w.tags||',',','||value||',')=0)");
    require(!matches.empty(),
            "no " + (p["agent"] == "default" ? "" : p["agent"] + " ") + "worker " + (p["tags"].empty() ? "" : "with " + p["tags"] + " ") + "on " + machine +
                " has ever joined, see orc workers");
    if (p["worktree"] == "0")
      require(matches.front().at("host") != "." || !fs::is_regular_file(launcher(project)),
              machine + " has no project folder, choose a worktree or another machine");
  }
  if (!machine.empty())
    p["tags"] += (p["tags"].empty() ? "@" : ",@") + machine;
  require(is_commit(p.at("base")), "invalid commit");
  require(chat || p.at("prompt").find_first_not_of(" \t\r\n") != string::npos, "empty assignment");
  if (!p["parent"].empty()) {
    number(p["parent"]);
    require(!q("SELECT 1 FROM tasks WHERE project=:project AND id=:parent").empty(), "assignment not found");
  }
  if (!p["request_id"].empty()) {
    name(p["request_id"]);
    auto old = q(R"SQL(SELECT t.id,t.status,
      t.policy=:policy AND t.prompt=:prompt AND :agent IN ('default',t.agent) AND t.tags=:tags AND t.private=:private AND t.model=:model AND t.auto=CAST(:auto AS INTEGER) AND t.worktree=CAST(:worktree AS INTEGER)
        AND coalesce(t.parent,0)=CAST(:parent AS INTEGER)
        AND r.original_base=:base AS same
      FROM requests r JOIN tasks t ON t.id=r.task
      WHERE r.project=:project AND r.request_id=:request_id)SQL");
    if (!old.empty()) {
      require(old.front().at("same") == "1", "request ID already used with different arguments");
      old.front().erase("same");
      old.front()["replayed"] = "1";
      return old;
    }
  }
  auto created = q("INSERT INTO tasks(private,project,prompt,agent,tags,base,policy,submitted,model,parent,auto,worktree) "
           "VALUES(:private,:project,:prompt,:agent,:tags,:base,:policy,:base,:model,NULLIF(:parent,''),:auto,:worktree) RETURNING id,status");
  if (!p["request_id"].empty()) {
    p["id"] = created.front().at("id");
    q("INSERT INTO requests VALUES(:project,:request_id,:id,:base)");
  }
  return created;
}

// What a request may do. The token of a job opens its mailbox, the token of a run belongs to its
// worker, and a person has none. Fills in the job and the run, and returns the state of the run.
string authorize(DB &db, Row &p, const string &worker, bool mail) {
  const string op = p.at("op");
  const bool supervision = op == "beat" || op == "finish";
  if (worker == "#mail")
    require(mail, "mailbox access denied");
  else if (!worker.empty())
    require((op == "claim" || supervision) && p["worker"] == worker, "worker access denied");
  if (mail)
    require(op == "memo" || op == "reply" || op == "block" || op == "list" || op == "show" || op == "active", "mailbox access denied");
  else if (p.contains("token"))
    require(supervision, "run access denied");
  else
    require(!supervision && op != "reply", "missing token");
  if (!mail && !supervision)
    return {};
  const string live = "r.status='running' AND r.expires>" + now;
  const auto match = db.query("SELECT t.id,r.id AS run,r.worker,r.status AS run_status,t.private,t.policy FROM runs r JOIN tasks t ON "
                              "t.current=r.id WHERE t.project=:project AND r." + string(mail ? "mail" : "token") + "=:token AND (" +
                              (op == "finish" ? "1" : op == "beat" ? "r.status='lost' OR " + live : live) + ")", p);
  require(!match.empty() && (mail || p["worker"] == match[0].at("worker")), superseded);
  const auto &run = match[0];
  if (mail) {
    const bool shared = run.at("private") == "0", other = !p["id"].empty() && p["id"] != run.at("id");
    require(shared || (op != "list" && (op != "active" || run.at("policy") == "chat") && !other), "access denied");
    require(!other || op == "show" || op == "reply", "access denied");
  }
  if (p["id"].empty() || supervision)
    p["id"] = run.at("id");
  p["run"] = run.at("run");
  return run.at("run_status");
}

// The end of a query for one page of a list. It goes on behind a job, or after a number of rows.
string page(Row &p) {
  p.try_emplace("limit", "12");
  number(p.at("limit"), 1, 12);
  if (p["skip"].empty())
    p["skip"] = "0";
  number(p["skip"], 0);
  if (p["cursor"].empty())
    return " LIMIT :limit OFFSET :skip";
  number(p["cursor"]);
  return " LIMIT :limit";
}
// A response has a limit, so keep only as many rows as fit, but at least LEAST.
void trim(Rows &rows, size_t least = 0) {
  size_t size = 0, keep = 0;
  for (; keep < rows.size(); ++keep) {
    for (const auto &[key, value] : rows[keep])
      size += key.size() + value.size() + 6; // as JSON it can be up to six times this
    if (size >= 512 * 1024 && keep >= least)
      break;
  }
  rows.resize(keep);
}
Rows history(DB &db, Row &p, bool mail) {
  const auto part = page(p);
  // An older orc asks for 12 at most, and takes fewer than that for the end.
  if (!p["most"].empty())
    p["limit"] = to_string(number(p["most"], 1, 100));
  auto rows = db.query(view + "WHERE t.project=:project" + (mail ? " AND t.private=0" : "") +
                       (p["cursor"].empty() ? "" : " AND t.id<:cursor") + " ORDER BY t.id DESC" + part, p);
  trim(rows, 12);
  for (auto &row : rows)
    if (row.at("title").empty())
      row.erase("title");
  return rows;
}

Rows machines(DB &db, Row &p) {
  const auto &project = p.at("project");
  auto workers = db.query(R"SQL(WITH capacity AS (
      SELECT w.*,)SQL" + now + R"SQL(-seen AS age,
        (SELECT count(*) FROM runs r JOIN tasks t ON t.id=r.task WHERE r.worker=w.name
          AND r.status='running' AND t.project=w.project AND r.interactive=0) AS busy
      FROM workers w WHERE project=:project)
      SELECT *,CASE WHEN age<60 THEN 'online' ELSE 'stale' END AS liveness,
        CASE WHEN age<60 THEN max(0,slots-busy) ELSE 0 END AS free,
        CASE WHEN age>=60 THEN 'stale' WHEN busy>=slots THEN 'full' ELSE 'available' END AS state
      FROM capacity ORDER BY name)SQL" + page(p), p);
  const bool hosted = fs::is_regular_file(launcher(project));
  for (auto &w : workers) {
    const bool server = hosted && w.at("host") == ".";
    w["project_folder"] = server ? "0" : "1";
    if (server && w.at("busy") == "0")
      w["state"] = "on-demand";
    const auto deferred = cooling(db, project, w.at("name"));
    if (deferred.empty())
      continue;
    w["deferred_agents"] = deferred;
    // It can name an agent that is no longer offered, so look for each that is.
    std::istringstream offered(w.at("agent"));
    bool all = true;
    for (string agent; std::getline(offered, agent, ',');)
      all = all && ("," + deferred + ",").find("," + agent + ",") != string::npos;
    if (all) {
      w["free"] = "0";
      w["state"] = "provider backoff";
    }
  }
  return workers;
}

Row health(DB &db, Row &p) {
  auto info = build_info();
  info["project"] = p.at("project");
  info["schema"] = "3";
  info["sqlite"] = sqlite3_libversion();
  info["routing"] = fs::is_regular_file(launcher(p.at("project"))) ? "on demand" : "polling";
  if (p.at("op") == "doctor") {
    info["integrity"] = db.query("PRAGMA quick_check(1)").front().at("quick_check");
    info["journal"] = db.query("PRAGMA journal_mode").front().at("journal_mode");
    // maintenance.py writes this only after a verified snapshot.
    std::time_t saved = 0;
    std::ifstream(home / "last-backup") >> saved;
    info["last_backup"] = to_string(saved);
    info["backup"] = saved <= 0 ? "never" : std::time(nullptr) - saved > 36 * 3600 ? "STALE" : "ok";
    info["disk_free_bytes"] = to_string(fs::space(home).available);
  }
  for (auto &r : db.query("SELECT status,count(*) n FROM tasks WHERE project=:project GROUP BY status", p))
    info["tasks_" + r.at("status")] = r.at("n");
  return info;
}

// Adds what happened to a job, oldest first, each part as JSON in one field. A job reads only its own messages.
void details(DB &db, const Row &p, Row &task, bool mail) {
  const auto last = db.query("SELECT kind FROM events WHERE task=:id ORDER BY id DESC LIMIT 1", p);
  if (!last.empty())
    task["last_event"] = last.front().at("kind");
  if (!p.contains("full") || p.at("full") != "1")
    return;
  auto newest = [&](const string &what) {
    auto rows = db.query("SELECT " + what + " WHERE task=:id ORDER BY id DESC LIMIT 200", p);
    trim(rows);
    std::reverse(rows.begin(), rows.end());
    return json(rows);
  };
  if (!mail || task["run"] == p.at("run"))
    task["thread"] = newest("id,sender,body,created FROM messages");
  if (!mail) {
    task["runs"] = newest("id,worker,branch,session,status,actual_base,started,finished,detail FROM runs");
    task["events"] = newest("id,run,kind,created FROM events");
  }
}

// What a run printed, as hexadecimal: 32 pieces from one on, or the last bytes.
Rows output(DB &db, Row &p, const Row &task) {
  auto q = [&](const string &sql) { return db.query(sql, p); };
  const auto &after = p.at("after");
  long long cursor;
  const auto end = after.data() + after.size();
  auto [ptr, ec] = std::from_chars(after.data(), end, cursor);
  require(ec == std::errc{} && ptr == end && cursor >= 0, "invalid number: " + after);
  if (p["run"].empty())
    p["run"] = task.at("run");
  require(!q("SELECT 1 FROM runs WHERE task=:id AND id=:run").empty(), "run not found");
  // Rows from before version 3 are hexadecimal already.
  const string piece = "CASE typeof(chunk) WHEN 'blob' THEN lower(hex(chunk)) ELSE chunk END AS chunk FROM logs WHERE run=:run AND ";
  if (p["tail"].empty())
    return q("SELECT id,run," + piece + "id>:after ORDER BY id LIMIT 32");
  const size_t wanted = 2 * size_t(number(p["tail"], 1, 1048576));
  // Read backwards in small pages. A single response cannot exceed the wire row limit.
  std::vector<string> pieces;
  size_t size = 0;
  p["before"] = "9223372036854775807";
  while (size < wanted) {
    auto rows = q("SELECT id," + piece + "id<:before ORDER BY id DESC LIMIT 8");
    if (rows.empty())
      break;
    for (auto &r : rows) {
      size += r["chunk"].size();
      pieces.push_back(std::move(r["chunk"]));
    }
    p["before"] = rows.back().at("id");
  }
  string all;
  for (auto r = pieces.rbegin(); r != pieces.rend(); ++r)
    all += *r;
  return {{{"run", p["run"]}, {"chunk", all.substr(size > wanted ? size - wanted : 0)}}};
}

// A message in a job's thread, and what it means for the job.
Rows say(DB &db, Row &p, const Row &task, bool mail) {
  auto q = [&](const string &sql) { return db.query(sql, p); };
  const auto &op = p.at("op"), &status = task.at("status");
  auto &body = p.at("body");
  require(body.find_first_not_of(" \t\r\n") != string::npos, "empty message");
  if (mail) {
    // Messages can be read by other jobs in the project.
    const auto &secret = p.at("token");
    for (size_t pos = 0; (pos = body.find(secret, pos)) != string::npos; pos += secret.size())
      body.replace(pos, secret.size(), secret.size(), '*');
  }
  p["sender"] = mail ? "run-" + p["run"] : "human";
  if (op == "resolve") {
    const bool chat = task.at("policy") == "chat";
    require(chat ? status != "completed" : status == "review", chat ? "already closed" : "not in review");
    require(p["run"].empty() || p["run"] == task.at("run"), "this job has another attempt, review it separately");
    q("UPDATE tasks SET status='completed',memo=:body,explicit=1 WHERE id=:id");
  } else if (op == "block") {
    require(status == "running", "not running");
    q("UPDATE tasks SET status='blocked',explicit=1,memo=:body WHERE id=:id");
  } else if (op == "resume") {
    require(status == "blocked", "assignment is not blocked");
    require(task.at("run_status") == "running", "run ended, send guidance and retry");
    q("UPDATE tasks SET status='running',memo='',explicit=0 WHERE id=:id");
    p["sender"] = "human/resume";
  } else if (op == "memo") {
    require(status != "blocked", "resume or stop before replacing an open question");
    q("UPDATE tasks SET explicit=1,memo=:body WHERE id=:id");
  }
  return q("INSERT INTO messages(task,sender,body) VALUES(:id,:sender,:body) RETURNING id");
}

// stop, open and retry
Rows change(DB &db, Row &p, const string &op, const Row &task) {
  auto set = [&](const string &what) { return db.query("UPDATE tasks SET " + what + " WHERE id=:id RETURNING id,status", p); };
  const auto &status = task.at("status");
  const bool chat = task.at("policy") == "chat", ran = !task.at("run").empty();
  const bool live = !db.query("SELECT 1 FROM runs WHERE task=:id AND status='running'", p).empty();
  if (op == "stop") {
    // Nobody came to open it, so it is what it was before.
    if (status == "queued" && ran)
      return set("say='',onto='',status=" + earlier + ",policy=CASE policy WHEN 'open' THEN 'submitted' ELSE policy END");
    // The worker of a lost job is told if it ever comes back.
    if (status == "failed" || status == "lost")
      return set("status='stopped'");
    require(status == "queued" || live, "assignment is not active");
    return set("memo=CASE status WHEN 'blocked' THEN '' ELSE memo END,"
               "explicit=CASE status WHEN 'blocked' THEN 0 ELSE explicit END,"
               "status=CASE status WHEN 'queued' THEN 'stopped' ELSE 'stopping' END");
  }
  require(op == "open" || op == "retry", "unknown operation");
  require(!live && status != "queued" && status != "running" && status != "stopping", "already active");
  if (op == "open") {
    require(chat || ran, "never ran");
    // With a commit to merge, the work is then compared with that commit.
    require(p["onto"].empty() || (ran && is_commit(p["onto"])), "invalid commit");
    p.try_emplace("say", "");
    return set("status='queued',say=:say,onto=:onto,base=CASE :onto WHEN '' THEN base ELSE :onto END,"
               "policy=CASE policy WHEN 'chat' THEN policy ELSE 'open' END");
  }
  require(!chat, "a chat is not retried");
  // Authored memos and questions remain in messages. A fresh run owns its own preview.
  return set("status='queued',current=NULL,memo='',explicit=0,policy='submitted',say='',onto=''");
}

Rows handle(DB &db, Row &p, const string &worker, bool read_only) {
  const string op = p.at("op");
  const bool mail = p.contains("token") && p["token"].starts_with("m-");
  const auto run_status = authorize(db, p, worker, mail);
  const auto project = name(p.at("project"));
  if (op == "init") {
    db.query("INSERT OR IGNORE INTO projects VALUES(:project)", p);
    return {{{"project", project}}};
  }
  require(!db.query("SELECT 1 FROM projects WHERE name=:project", p).empty(), "unknown project, run orc init");
  if (op == "assign" || op == "chat")
    return assign(db, p, project);
  if (op == "claim")
    return claim(db, p, read_only);
  if (op == "beat" || op == "finish")
    return supervise(db, p, op, run_status);
  // A chat can publish a title without giving other agents access to its conversation.
  if (op == "active")
    return db.query(R"SQL(SELECT t.id,t.status,t.agent,r.worker,
      coalesce(a.title,substr(t.prompt,1,min(80,instr(t.prompt||char(10),char(10))-1))) AS title
      FROM tasks t LEFT JOIN runs r ON r.id=t.current LEFT JOIN titles a ON a.task=t.id
      WHERE t.project=:project AND (t.private=0 OR a.task IS NOT NULL)
        AND t.status IN ('running','blocked','queued','stopping','review')
      ORDER BY (t.status='blocked') DESC,t.id DESC LIMIT 100)SQL", p);
  if (op == "usage")
    return db.query(R"SQL(SELECT t.agent,t.model,r.worker,count(*) AS runs,
      sum(r.status='running') AS active,count(m.input_tokens) AS metered,
      sum(m.input_tokens) AS input_tokens,sum(m.output_tokens) AS output_tokens,
      sum(coalesce(m.prior_seconds,0)+max(0,coalesce(r.finished,CAST(strftime('%s','now') AS INTEGER))-r.started)) AS seconds
      FROM tasks t JOIN runs r ON r.task=t.id LEFT JOIN meters m ON m.run=r.id
      WHERE t.project=:project GROUP BY t.agent,t.model,r.worker ORDER BY seconds DESC,t.agent,t.model,r.worker)SQL", p);
  if (op == "workers")
    return machines(db, p);
  if (op == "status" || op == "doctor")
    return {health(db, p)};
  if (op == "list")
    return history(db, p, mail);
  if (op == "inbox") // what waits for a person, questions first
    return db.query(view + "WHERE t.project=:project AND t.memo!='' AND t.status IN ('blocked','review') "
                           "ORDER BY (t.status='blocked') DESC,(t.status='review') DESC,t.id DESC" + page(p), p);
  number(p.at("id"));
  auto found = db.query(view + "WHERE t.project=:project AND t.id=:id" +
                        (mail ? " AND (t.private=0 OR t.current=:run)" : ""), p);
  require(!found.empty(), "assignment not found");
  Row &task = found.front();
  if (op == "title") {
    const auto &title = p.at("title");
    require(title.size() <= 256 && title.find_first_of("\r\n") == string::npos, "expected a short, one-line title");
    if (title.empty())
      db.query("DELETE FROM titles WHERE task=:id", p);
    else {
      require(!db.query("SELECT 1 FROM tasks WHERE id=:id AND (private=0 OR policy='chat')", p).empty(),
              "cannot publish a private job");
      db.query("INSERT INTO titles VALUES(:id,:title) ON CONFLICT(task) DO UPDATE SET title=:title", p);
    }
    return {{{"id", p.at("id")}, {"title", title}}};
  }
  if (op == "show") {
    if (task.at("title").empty())
      task.erase("title");
    details(db, p, task, mail);
    return found;
  }
  if (op == "logs")
    return output(db, p, task);
  // Closing a failed or lost job gives up on it. Never turn a stale merge acknowledgement
  // into a stop. Closing a chat also ends its agent, once the worker sees it.
  const bool dead = task["status"] == "failed" || task["status"] == "lost";
  if (op == "resolve" && dead && p["run"].empty() && task["policy"] != "chat")
    return change(db, p, "stop", task);
  if (op == "block" || op == "resume" || op == "resolve" || op == "send" || op == "memo" || op == "reply")
    return say(db, p, task, mail);
  return change(db, p, op, task);
}
} // namespace

string hex(const string &s) {
  const char *digits = "0123456789abcdef";
  string out;
  out.reserve(2 * s.size());
  for (unsigned char c : s) {
    out += digits[c / 16];
    out += digits[c % 16];
  }
  return out;
}
string decode(const string &s) {
  require(s.size() % 2 == 0, "invalid hex");
  string out;
  out.reserve(s.size() / 2);
  auto nibble = [](char c) {
    if (c >= '0' && c <= '9')
      return c - '0';
    if (c < 'a' || c > 'f')
      fail("invalid hex");
    return c - 'a' + 10;
  };
  for (size_t i = 0; i < s.size(); i += 2)
    out += char(16 * nibble(s[i]) + nibble(s[i + 1]));
  return out;
}
string nonce() { return codec().query("SELECT lower(hex(randomblob(24))) AS value")[0]["value"]; }
string json(const Row &row) {
  string out = "{";
  for (auto &[k, v] : row) {
    if (out.size() > 1)
      out += ',';
    out += quote(k) + ":" + quote(v);
  }
  return out + "}";
}
string json(const Rows &rows) {
  string out = "[";
  for (auto &row : rows) {
    if (out.size() > 1)
      out += ',';
    out += json(row);
  }
  return out + "]";
}
Row parse(const string &s) {
  require(s.starts_with("{") && s.find('\0') == string::npos, "expected JSON object");
  for (size_t i = 0; i < s.size(); ++i)
    if (s[i] == '\\')
      require(s.compare(++i, 5, "u0000") != 0, "NUL field");
  Row row;
  for (auto &pair :
       codec().query("SELECT key,value,type FROM json_each(:s) LIMIT 33", {{"s", s}})) {
    require(pair["type"] == "text" && pair["value"].find('\0') == string::npos,
            "expected string fields");
    require(row.size() < 32 && row.emplace(pair["key"], pair["value"]).second, "invalid fields");
  }
  return row;
}
Rows parse_rows(const string &s) {
  require(s.starts_with("["), "bad response");
  Rows rows;
  for (auto &item : codec().query("SELECT type,value FROM json_each(:s) LIMIT 257", {{"s", s}})) {
    require(item.at("type") == "object" && rows.size() < 256, "invalid response row");
    rows.push_back(parse(item.at("value")));
  }
  return rows;
}
Rows dispatch(Row req, const string &restricted_worker) {
  require(req.at("v") == "1", "unsupported protocol");
  project_name(req.at("project"));
  for (auto &[key, value] : req)
    require(value.size() <= (key == "chunk" ? 2 * log_batch : 65536), "field too large");
  require(req["tags"].size() <= 1024, "too many tags");
  auto &db = database();
  const auto &op = req.at("op");
  bool read = op == "claim" || op == "status" || op == "doctor" || op == "list" || op == "inbox" ||
              op == "show" || op == "logs" || op == "workers" || op == "active" || op == "usage";
  bool committed = false;
  db.script(read ? "BEGIN" : "BEGIN IMMEDIATE");
  try {
    // Readers normally use a WAL snapshot without taking the single writer lock.
    // Reopen as a writer instead of upgrading a potentially stale snapshot.
    // No claim is made from a read snapshot. Only an unchanged, idle
    // registration can finish without reopening under the writer lock.
    bool needs_writer = false;
    if (op == "claim") {
      req.try_emplace("host", "");
      needs_writer = db.query(fresh_worker, req).empty() || !db.query(queued_work, req).empty();
    }
    if (read && (needs_writer ||
        !db.query("SELECT 1 FROM runs WHERE status='running' AND expires<=" + now + " LIMIT 1")
             .empty())) {
      db.script("ROLLBACK");
      db.script("BEGIN IMMEDIATE");
      read = false;
    }
    if (!read)
      expire(db);
    auto result = handle(db, req, restricted_worker, read);
    db.script("COMMIT");
    committed = true;
    if ((op == "assign" || op == "chat" || op == "retry" || op == "open") && !result.front().contains("replayed") &&
        !launch(req.at("project"))) {
      result.front()["warning"] = "launcher failed, assignment queued";
      // Never turn a committed assignment into a failed response.
      try {
        db.query("INSERT INTO events(task,kind) SELECT id,'launcher failed' FROM tasks "
                 "WHERE id=:id AND status='queued'", result.front());
      } catch (const std::exception &e) {
        std::cerr << "orc: cannot record launcher failure: " << e.what() << '\n';
      }
    }
    return result;
  } catch (...) {
    if (!committed)
      db.script("ROLLBACK");
    throw;
  }
}
void serve(const string &worker, const string &project) {
  std::vector<char> line(1024 * 1024);
  while (std::cin.getline(line.data(), line.size())) {
    try {
      auto req = parse(string(line.data(), std::cin.gcount() - (std::cin.eof() ? 0 : 1)));
      require(project.empty() || req.at("project") == project, "project access denied");
      auto rows = dispatch(req, worker);
      std::cout << json(rows) << std::endl;
    } catch (const std::exception &e) {
      std::cout << json(Row{{"error", e.what()}}) << std::endl;
    }
  }
}
Rows Client::ask(string op, Row p) const {
  p["v"] = "1";
  p["op"] = op;
  p["project"] = project;
  if (!token.empty()) {
    p["token"] = token;
    p["worker"] = worker;
  }
  if (host.empty()) {
    try {
      return dispatch(std::move(p));
    } catch (const std::runtime_error &e) {
      if (e.what() == superseded)
        throw Superseded(superseded);
      throw;
    }
  }
  return exchange_ssh(host, project, op, json(p) + "\n");
}
Rows Client::jobs(size_t most) const {
  Rows all;
  for (Row p;;) {
    const size_t want = most ? std::min<size_t>(100, most - all.size()) : 100;
    p["most"] = to_string(want);
    auto page = ask("list", p);
    // An older orc sends 12 whatever was asked, and a newer one fewer than asked if they are long.
    const bool end = page.size() < std::min<size_t>(12, want);
    page.resize(std::min(page.size(), want));
    std::move(page.begin(), page.end(), std::back_inserter(all));
    if (end || all.size() == most)
      return all;
    p["cursor"] = all.back().at("id");
  }
}
Rows Client::workers() const {
  Rows all;
  for (Row p;; p["skip"] = to_string(all.size())) {
    auto page = ask("workers", p);
    std::move(page.begin(), page.end(), std::back_inserter(all));
    if (page.size() < 12)
      return all;
  }
}
void Client::logs(Row &from, const std::function<void(const Row &)> &use) const {
  for (;;) {
    const auto page = ask("logs", from);
    for (const auto &r : page)
      use(r);
    if (page.size() < 32 && !from["tail"].empty())
      return;
    if (!page.empty()) {
      from["after"] = page.back().at("id");
      from["run"] = page.back().at("run"); // a retry must not change what is read
    }
    if (page.size() < 32)
      return;
  }
}
} // namespace orc
