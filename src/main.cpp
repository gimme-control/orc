#include "display.hpp"
#include <cstring>
#include <sys/stat.h>
#include <tuple>
#include <utility>

namespace orc {
fs::path home, exe;
Options::Options(Args input) {
  auto end = std::find(input.begin(), input.end(), "--");
  args.assign(input.begin(), end);
  if (end != input.end())
    cmd.assign(end + 1, input.end());
}
string Options::get(const string &key, string fallback) {
  auto it = std::find(args.begin(), args.end(), key);
  if (it == args.end())
    return fallback;
  require(it + 1 != args.end(), "missing value for " + key);
  string v = it[1];
  args.erase(it, it + 2);
  return v;
}
bool Options::flag(const string &key) {
  auto it = std::find(args.begin(), args.end(), key);
  if (it == args.end())
    return false;
  args.erase(it);
  return true;
}
string Options::pop() {
  require(!args.empty(), "missing argument");
  string s = args.front();
  args.erase(args.begin());
  return s;
}
void Options::done() const {
  if (!args.empty())
    fail("unexpected argument: " + args.front());
}

namespace {
// `orc COMMAND -h` asks for that command's help.
bool short_help(Options &o) {
  if (o.args.empty() || o.args.front() != "-h")
    return false;
  o.args.erase(o.args.begin());
  return true;
}
string default_name() {
  auto saved = exec({"git", "config", "--local", "--get", "orc.project"}).out;
  if (!saved.empty())
    return saved.substr(0, saved.find('\n'));
  string found = fs::path(toplevel()).filename();
  for (auto &ch : found)
    if (!isalnum(static_cast<unsigned char>(ch)) && !strchr("_.-", ch))
      ch = '-';
  found.erase(0, found.find_first_not_of(".-"));
  return found.empty() ? "project" : found.substr(0, 80);
}
// Two folders called app are usually two projects. Two clones of one repository are one.
void check_name(const string &project) {
  std::ifstream file(home / "checkouts" / (project + ".json"));
  string line;
  if (!std::getline(file, line))
    return;
  const auto other = parse(line).at("repo");
  if (other == toplevel())
    return;
  auto theirs = exec({"git", "-C", other, "rev-list", "--max-parents=0", "HEAD"});
  if (!theirs.code && theirs.out.find(first_commit()) == string::npos)
    fail("name taken: " + project);
}
// On the server every project has its own database.
void at_home(const string &project) {
  if (env("ORC_HOME").empty() && fs::is_directory(project_home(project)))
    home = project_home(project);
}
// The project that orc init saved in this repository, or an empty name. Nothing outside of one.
std::optional<string> saved_project() {
  // -z separates entries even when an invalid value contains a newline.
  const auto config = exec({"git", "config", "--local", "-z", "--get-regexp", "^orc[.]project$"});
  if (config.code != 0 && config.code != 1)
    return {};
  string project;
  std::istringstream entries(config.out);
  for (string entry; std::getline(entries, entry, '\0');) {
    require(entry.starts_with("orc.project\n"), "missing value in Orc configuration");
    project = name(entry.substr(12));
  }
  return project;
}

// One command that was typed, and the project it is about.
struct Call {
  const string op;
  Options o;
  const Style st;
  const bool machine; // --json
  Client c;
  const bool agent; // typed inside a job
  bool named = false; // the project came with --project, not from this folder
  bool here = false;  // init --here
  fs::path route{};   // the file that says where its coordinator is
  Row p{};            // what the coordinator is asked
  View view{};
};

// False if there is no project here yet, so all that orc can do is say how to start.
bool find_project(Call &k) {
  auto &project = k.c.project;
  if (k.op == "init") {
    require(!exec({"git", "rev-parse", "--show-toplevel"}).code, "not a Git repository");
    require(!exec({"git", "rev-parse", "--verify", "HEAD"}).code, "no commit yet");
    if (project.empty())
      project = k.o.args.empty() ? default_name() : k.o.pop();
    error_context().id = project;
    project_name(project);
    require(project.front() != '.' && project.find('@') == string::npos, "invalid name: " + project);
    check_name(project);
  }
  k.named = !project.empty();
  if (!k.named) {
    const auto saved = saved_project();
    if (k.op == "home" && (!saved || saved->empty()))
      return false;
    require(bool(saved), "cannot read Orc configuration");
    project = *saved;
  }
  require(!project.empty(), "this folder is not an Orc project");
  project_name(project);
  if (k.named && (k.op == "run" || k.op == "chat" || k.op == "merge" || k.op == "diff" || k.op == "worker"))
    check_name(project);
  error_context().project = project;
  return true;
}
void find_coordinator(Call &k, bool local) {
  auto &host = k.c.host;
  k.route = home / "routes" / k.c.project;
  // init follows the login, whatever this project used before.
  if (k.op == "init" && host.empty())
    host = server();
  if (local)
    host.clear();
  else if (!k.agent && host.empty() && fs::exists(k.route)) {
    std::ifstream file(k.route);
    require(bool(std::getline(file, host)), "cannot read pinned coordinator");
    name(host);
  }
  if (host.empty() && !k.agent)
    at_home(k.c.project);
}

// The one argument that is text. After -- it can look like an option.
string text(Options &o) {
  if (o.cmd.empty())
    return o.pop();
  require(o.cmd.size() == 1, "expected one text argument");
  return std::exchange(o.cmd, {}).front();
}
void take_id(Call &k) { error_context().id = k.p["id"] = k.o.pop(); }
void end(const Options &o) {
  o.done();
  require(o.cmd.empty(), "unexpected command");
}
// The job that the ID names.
Row job(const Call &k) { return k.c.ask("show", {{"id", k.p.at("id")}}).at(0); }

// Prints the answer to OP, which is what the coordinator calls the command.
int answer(Call &k, const string &op, const Rows &rows) {
  if (k.machine) {
    // One at a time. All of them can be many megabytes.
    const char *before = "[";
    for (const auto &r : rows)
      std::cout << std::exchange(before, ",") << json(r);
    std::cout << (rows.empty() ? "[]\n" : "]\n");
    return 0;
  }
  k.view.op = op;
  k.view.request = k.p;
  render(std::cout, k.st, k.view, rows);
  return 0;
}

int init(Call &k) {
  end(k.o);
  const auto root = checkout_root();
  const auto &project = k.c.project, &host = k.c.host;
  if (hosted(k.c))
    host_project(project);
  const auto rows = k.c.ask("init");
  git(".", {"config", "--local", "orc.project", project});
  if (host.empty())
    fs::remove(k.route);
  else
    save(k.route, host + "\n");
  // Keep trusted checkout paths outside the repository. The generic desktop
  // adapter only accepts a project name, never a caller-supplied directory.
  save(home / "checkouts" / (project + ".json"), json(Row{{"repo", root}}));
  // Never touch services for a database that is not the usual one.
  if (env("ORC_HOME").empty() && (host.empty() || k.here))
    k.view.service = work_here(project, host) ? 1 : 2;
  return answer(k, "init", rows);
}

// A chat opens at once, here in this terminal.
int open_chat(Call &k) {
  const auto created = k.c.ask("chat", k.p).at(0);
  const auto id = to_string(number(created.at("id")));
  std::cout << "Chat " << id << ". Leave with Ctrl-b d, return with orc attach " << id << ".\n";
  if (created.contains("warning"))
    std::cout << "Chat queued. No worker started yet.\n";
  if (!k.view.note.empty())
    std::cout << k.view.note << '\n';
  std::cout.flush();
  k.p = {{"id", id}};
  return k.st.tty ? attach(k.c, job(k), false) : 0;
}

// Someone can edit files after the worker has saved its last commit.
void check_saved(const Row &task) {
  require(task.at("run_status") != "lost", "check the disconnected worker before using its branch");
  require(task.at("detail").find("NOT committed") == string::npos &&
              task.at("detail").find("push failed") == string::npos,
          "work was not saved or pushed, inspect the worker before using this branch");
  if (task.at("session").empty() || task.at("run_status") == "running")
    return;
  const auto tree = home / "runs" / project_name(task.at("session")) / "work";
  if (fs::exists(tree / ".git")) {
    require(git(tree, {"symbolic-ref", "HEAD"}) == "refs/heads/" + task.at("branch"), "worktree branch changed");
    require(git(tree, {"status", "--porcelain"}).empty(), "commit worktree changes before merging or switching agents");
  }
}

// run and chat
int submit(Call &k) {
  auto [o, p] = std::tie(k.o, k.p);
  const bool chat = k.op == "chat";
  p["agent"] = o.get("--agent", "default");
  p["model"] = o.get("--model");
  p["machine"] = o.get("--machine");
  p["request_id"] = o.get("--request-id");
  p["tags"] = o.get("--requires");
  p["parent"] = o.get("--parent");
  p["private"] = o.flag("--private") ? "1" : "0";
  if (chat && o.flag("--auto"))
    p["auto"] = "1";
  const bool folder = chat && o.flag("--no-worktree");
  if (folder)
    p["worktree"] = "0";
  if (folder && p["machine"].empty() && hosted(k.c)) { // the server has no project folder
    std::ifstream file(home / "name");
    if (!std::getline(file, p["machine"])) {
      const auto host = checked({"hostname", "-s"});
      p["machine"] = host.substr(0, host.find('\n'));
    }
  }
  const bool handoff = chat && std::find(o.args.begin(), o.args.end(), "--from") != o.args.end();
  const auto from = handoff ? o.get("--from") : "";
  require(!handoff || !from.empty(), "expected a source ID for --from");
  const auto base = from.empty() ? o.get("--base", "HEAD") : "";
  p["prompt"] = chat && o.args.empty() && o.cmd.empty() ? "" : text(o);
  end(o);
  if (!from.empty()) {
    require(p["parent"].empty(), "--from chooses the parent");
    const auto source = k.c.ask("show", {{"id", from}}).at(0);
    require(source.at("run_status") != "running" && source.at("status") != "queued" &&
                source.at("status") != "lost" && !source.at("session").empty(),
            "finish or stop the session before switching agents");
    require(source.at("branch").empty() || (hosted(k.c) && source.at("host") == ".") || has_ref("refs/heads/" + source.at("branch")),
            "source branch unavailable here, fetch the branch before switching agents");
    check_saved(source);
    const auto message = p["prompt"].empty() ? "Review the existing work and wait for instructions." : p["prompt"];
    const auto next = follow_up(k.c, source, message);
    p["parent"] = from;
    p["prompt"] = next.at("prompt");
    p["base"] = next.at("base");
  } else {
    const auto found = exec({"git", "rev-parse", "--verify", "--quiet", "--end-of-options", base + "^{commit}"});
    require(!found.code, "invalid base: " + base);
    p["base"] = found.out.substr(0, found.out.find('\n'));
  }
  if (!folder && !k.machine && !exec({"git", "--no-optional-locks", "status", "--porcelain"}).out.empty())
    k.view.note = "Your changes that are not committed are not part of this job.";
  if (hosted(k.c))
    send_commit(k.c.project, p["base"]);
  if (chat && !k.machine)
    return open_chat(k);
  const string op = chat ? "chat" : "assign";
  return answer(k, op, k.c.ask(op, p));
}

// One word for people: answer a job that waits, leave a note on one that works, or go
// on with one that has ended.
int reply(Call &k) {
  auto [o, p] = std::tie(k.o, k.p);
  if (!k.agent)
    p["request_id"] = o.get("--request-id");
  const bool note = !k.agent && o.flag("--note");
  const bool answering = !k.agent && !note && o.flag("--answer");
  if (!k.agent || o.args.size() + o.cmd.size() > 1)
    take_id(k);
  p["body"] = text(o);
  end(o);
  if (k.agent)
    return answer(k, "reply", k.c.ask("reply", p));
  // The session may have changed state since the user started writing.
  if (note || answering) {
    const string op = note ? "send" : "resume";
    auto rows = k.c.ask(op, p);
    rows.at(0)["reply"] = note ? "noted" : "answered";
    if (note)
      k.view.note = "The agent is not told.";
    return answer(k, op, rows);
  }
  const auto task = job(k);
  const auto &status = task.at("status");
  string op = "send", became = "noted", from; // for --json
  if (status == "blocked" && task.at("run_status") == "running") {
    op = "resume";
    became = "answered";
  } else if (status == "blocked")
    k.view.note = "Its run has ended. Start it again with: orc retry " + p["id"];
  else if (status != "queued" && status != "running" && status != "stopping") {
    op = "assign";
    became = "started";
    if (k.named)
      check_name(k.c.project);
    require(p["body"].find_first_not_of(" \t\r\n") != string::npos, "empty message");
    check_saved(task);
    auto next = follow_up(k.c, task, p["body"]);
    next["request_id"] = p["request_id"];
    from = next.extract("branch").mapped();
    k.view.note = "It continues job " + p["id"] + (from.empty() ? "." : ", from its changes. Merging it takes both.");
    p = next;
    if (hosted(k.c))
      send_commit(k.c.project, p["base"]);
  }
  auto rows = k.c.ask(op, p);
  rows.at(0)["reply"] = became;
  rows.at(0)["from"] = from;
  return answer(k, op, rows);
}

int close(Call &k) {
  take_id(k);
  k.p["body"] = k.o.args.empty() && k.o.cmd.empty() ? "Closed" : text(k.o);
  end(k.o);
  if (!k.machine)
    k.view.note = unmerged(job(k));
  return answer(k, "resolve", k.c.ask("resolve", k.p));
}

// diff and merge
int review(Call &k) {
  const bool stat = k.op == "diff" && k.o.flag("--stat");
  take_id(k);
  end(k.o);
  require(!k.machine, k.op + " has no --json");
  const auto task = job(k);
  if (k.op == "diff")
    return diff(k.c, task, stat);
  check_saved(task);
  std::cout << merge(k.c, task, title_of(task.at("prompt"), true)) << '\n';
  return 0;
}

int open_job(Call &k) {
  const bool yes = k.o.flag("--yes"), resolve = k.o.flag("--resolve");
  take_id(k);
  end(k.o);
  const auto task = job(k);
  if (resolve)
    require(!task.at("branch").empty() && task.at("run_status") != "running", "stop it first with orc stop " + task.at("id"));
  return attach(k.c, task, yes, resolve ? conflicts(k.c) : Row{});
}

int watch(Call &k) {
  auto &p = k.p;
  take_id(k);
  error_context().run = p["run"] = k.o.get("--run");
  p["tail"] = k.o.get("--tail");
  p["after"] = "0";
  end(k.o);
  if (!k.machine && p["tail"].empty()) {
    const auto task = job(k);
    if (task.at("run_status") == "running" && task.at("interactive") == "1" && p["run"].empty())
      return join(k.c, task, true);
    require(task.at("policy") != "chat", "a chat has no log");
    follow_logs(k.c, k.st, p);
    return 0;
  }
  // Logs on a terminal are cleaned. Piped logs stay byte for byte.
  const bool readable = !k.machine && k.st.tty;
  string rest;
  bool any = false;
  k.c.logs(p, [&](const Row &r) {
    if (k.machine)
      std::cout << (any ? "," : "[") << json(r);
    else if (const auto bytes = decode(r.at("chunk")); readable)
      std::cout << plain_lines(rest, bytes);
    else
      std::cout << bytes;
    any = true;
  });
  if (k.machine)
    std::cout << (any ? "]\n" : "[]\n");
  else if (readable)
    std::cout << (!rest.empty() ? plain_lines(rest, "\n") : any ? "" : "No output yet.\n");
  return 0;
}

int log(Call &k) {
  const auto bound = k.o.get("--limit");
  // A terminal shows a screenful by default. Scripts and --json still get everything.
  const bool screen = !k.machine && k.st.tty && bound.empty();
  const int limit = screen ? 21 : bound.empty() ? 0 : number(bound, 1, 10000);
  end(k.o);
  auto rows = k.c.jobs(limit);
  k.view.more = screen && rows.size() == 21;
  if (k.view.more)
    rows.pop_back();
  return answer(k, "list", rows);
}

int usage(Call &k) {
  end(k.o);
  return answer(k, "usage", k.c.ask("usage"));
}

int title(Call &k) {
  take_id(k);
  const auto label = text(k.o);
  require(label.find_first_of("\r\n") == string::npos, "expected a one-line title");
  k.p["title"] = clean(label, false);
  end(k.o);
  return answer(k, "title", k.c.ask("title", k.p));
}

int workspace(Call &k) {
  take_id(k);
  const auto tool = k.o.args.empty() ? "diff" : k.o.pop();
  end(k.o);
  require(!k.machine || tool == "path", "--json requires workspace ID path");
  return workspace_tool(k.c, job(k), tool, k.machine);
}

int workers(Call &k) {
  end(k.o);
  return answer(k, "workers", k.c.workers());
}
// status and doctor. orc on its own is the status followed by common commands.
int status(Call &k) {
  const bool brief = k.op == "status" && k.o.flag("--brief");
  end(k.o);
  if (brief || k.agent)
    return answer(k, "active", k.c.ask("active"));
  const string op = k.op == "doctor" ? "doctor" : "status";
  auto rows = k.c.ask(op);
  auto &info = rows.at(0);
  info["coordinator"] = k.view.coordinator;
  info["client_revision"] = ORC_REVISION;
  info["build_match"] = info.at("revision") == ORC_REVISION ? "yes" : "no";
  const auto all = k.c.workers();
  rows.insert(rows.end(), all.begin(), all.end());
  k.view.home = k.op == "home";
  return answer(k, op, rows);
}

int show(Call &k) {
  k.view.prompt = k.o.flag("--prompt");
  if (!k.agent || !k.o.args.empty())
    take_id(k);
  k.p["full"] = "1";
  end(k.o);
  const auto rows = k.c.ask("show", k.p);
  if (!k.machine)
    return answer(k, "show", rows);
  // Its history comes as JSON inside a field.
  Row own = rows.at(0);
  string history;
  for (const string part : {"thread", "runs", "events"})
    if (auto found = own.extract(part))
      history += "," + quote(part) + ":" + found.mapped();
  const auto fields = json(own);
  std::cout << "[" << fields.substr(0, fields.size() - 1) << history << "}]\n";
  return 0;
}

// An agent must not go on before the worker has seen the block and a person has answered.
string await_answer(const Client &c) {
  auto grace = std::chrono::steady_clock::now();
  for (;;) {
    std::this_thread::sleep_for(200ms);
    Row now;
    try {
      now = c.ask("show", {{"full", "1"}}).at(0);
    } catch (const Offline &) {
      // The question is saved. After an outage the worker reports in first.
      grace = std::chrono::steady_clock::now() + 60s;
      std::this_thread::sleep_for(2s);
      continue;
    } catch (const Superseded &) {
      if (std::chrono::steady_clock::now() >= grace)
        throw;
      std::this_thread::sleep_for(1s);
      continue;
    }
    if (now.at("status") == "running") {
      string said;
      for (const auto &message : parse_rows(now.at("thread")))
        if (message.at("sender") == "human/resume")
          said = message.at("body");
      return said;
    }
    require(now.at("status") == "blocked", "assignment interrupted before approval");
  }
}
// stop, retry, block and memo
int tell(Call &k) {
  if (!k.agent)
    take_id(k);
  if (k.op == "block" || k.op == "memo")
    k.p["body"] = text(k.o);
  end(k.o);
  auto rows = k.c.ask(k.op, k.p);
  if (k.agent && k.op == "block")
    rows.at(0)["answer"] = await_answer(k.c);
  return answer(k, k.op, rows);
}
int work(Call &k) {
  worker(k.c, k.o);
  return 0;
}

const std::map<string, int (*)(Call &)> actions{
    {"usage", usage}, {"title", title}, {"workspace", workspace},
    {"home", status}, {"status", status}, {"doctor", status}, {"workers", workers}, {"log", log},
    {"show", show}, {"watch", watch}, {"run", submit}, {"chat", submit}, {"reply", reply},
    {"stop", tell}, {"retry", tell}, {"block", tell}, {"memo", tell}, {"close", close},
    {"diff", review}, {"merge", review}, {"attach", open_job}, {"init", init}, {"worker", work}};

// The server end of a connection. A worker or a job on another machine gets a restricted one.
int serve_requests(Options &o, const string &project) {
  if (!project.empty())
    project_name(project);
  auto role = o.get("--worker");
  if (!role.empty())
    name(role);
  if (o.flag("--mailbox")) {
    require(role.empty(), "choose one role");
    role = "#mail";
  }
  require(role.empty() || !project.empty(), "restricted serve needs --project");
  o.done();
  if (!project.empty())
    at_home(project);
  serve(role, project);
  return 0;
}
} // namespace

int run(Args input) {
  if (!input.empty() && input.front() == "_pane")
    return pane(input);
  Options o(input);
  const bool machine = error_context().raw = o.flag("--json");
  const Style st = detect_style(o.flag("--verbose"));
  bool help = o.flag("--help") || short_help(o);
  const bool local = o.flag("--local"), alone = o.args.empty();
  const string op = alone ? "home" : o.pop();
  help = short_help(o) || help;
  error_context().op = op;
  if (op == "help") {
    const bool all = o.flag("--all");
    print_help(std::cout, st, o.args.empty() ? "" : o.args.front(), all);
    return 0;
  }
  require(op == "home" || find_command(op), "unknown command: " + op);
  // --json without a command prints the usage too.
  const bool agent = !env("ORC_MAIL").empty();
  if (help || (alone && machine) || (op == "home" && agent)) {
    print_help(std::cout, st, op == "home" ? "" : op);
    return 0;
  }
  if (op == "version") {
    o.done();
    if (machine)
      std::cout << json(Rows{build_info()}) << "\n";
    else
      render_version(std::cout, st);
    return 0;
  }
  if (op == "login") {
    require(!agent, "agent access denied");
    const auto host = o.args.empty() ? "" : o.pop();
    o.done();
    return login(host);
  }
  Client c{o.get("--connect", env("ORC_CONNECT")), o.get("--project", env("ORC_PROJECT")), env("ORC_MAIL"), {}};
  require(!agent || op == "memo" || op == "reply" || op == "block" || op == "show" || op == "log" || op == "status",
          "agent access denied");
  if (op == "serve")
    return serve_requests(o, c.project);
  Call k{op, o, st, machine, c, agent};
  k.here = op == "init" && k.o.flag("--here");
  if (!find_project(k)) {
    render_intro(std::cout, st);
    return 0;
  }
  find_coordinator(k, local);
  k.view.project = k.c.project;
  k.view.coordinator = k.c.host.empty() ? "local" : k.c.host;
  k.view.agent = agent;
  k.view.client = &k.c;
  return actions.at(op)(k);
}
} // namespace orc
int main(int argc, char **argv) {
  using namespace orc;
  try {
    std::ios::sync_with_stdio(false);
    std::cin.tie(nullptr);
    umask(0077);
    exe = fs::read_symlink("/proc/self/exe");
    home = fs::absolute(env("ORC_HOME", env("HOME") + "/.local/state/orc"));
    return run(Args(argv + 1, argv + argc));
  } catch (const std::exception &e) {
    std::cout.flush();
    try {
      std::cerr << error_text(e.what());
    } catch (...) {
      std::cerr << "orc: " << e.what() << "\n";
    }
    return 1;
  }
}
