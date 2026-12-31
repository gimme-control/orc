#include "orc.hpp"
#include <condition_variable>
#include <csignal>
#include <future>
#include <regex>
#include <unistd.h>
#include <fcntl.h>
#include <sys/file.h>
#include <cerrno>

namespace orc {
namespace {
using Clock = std::chrono::steady_clock;
std::atomic_bool quitting = false;
std::mutex integration;
// A job script can leave a file called hold: until when its agent cannot work, in Unix time,
// and why. The coordinator starts no other job for that agent before, see cooling() in store.cpp.
string held(const fs::path &hold) {
  std::ifstream file(hold);
  std::time_t until = 0;
  string why;
  if (!(file >> until >> std::ws) || !std::getline(file, why))
    return {};
  until = std::min(until, std::time(nullptr) + 8 * 86400) + 59; // shown in whole minutes
  std::tm utc{};
  gmtime_r(&until, &utc);
  char text[20];
  std::strftime(text, sizeof(text), "%Y-%m-%d %H:%M", &utc);
  return string(", held until ") + text + " UTC: " + why;
}
// All polling processes sharing ORC_HOME compete for these local reservations.
// The kernel drops a reservation on exit, including an unclean shutdown.
struct Reservation {
  int fd = -1;
  ~Reservation() { if (fd >= 0) close(fd); }
  bool acquire(const string &prefix, int count) {
    if (!count)
      return true;
    fs::create_directories(home / "capacity");
    for (int i = 0; i < count; ++i) {
      auto file = home / "capacity" / (prefix + to_string(i));
      fd = open(file.c_str(), O_CREAT | O_RDWR | O_NOFOLLOW | O_CLOEXEC, 0600);
      require(fd >= 0, "cannot open capacity lock");
      if (!flock(fd, LOCK_EX | LOCK_NB))
        return true;
      require(errno == EWOULDBLOCK, "cannot reserve slot");
      close(fd);
      fd = -1;
    }
    return false;
  }
};

// End what a job started in a process group of its own, as agents do for their commands.
// Everything a job starts inherits its mailbox key, which no other process has.
void end_leftovers(const string &key) {
  const string mark = '\0' + ("ORC_MAIL=" + key) + '\0';
  bool found = !key.empty();
  for (int round = 0; found && round < 20; ++round) { // again, because one may have just started another
    found = false;
    std::error_code ec;
    for (auto entry = fs::directory_iterator("/proc", ec); !ec && entry != fs::directory_iterator(); entry.increment(ec)) {
      const auto pid = entry->path().filename().string();
      if (pid.find_first_not_of("0123456789") != string::npos || pid == to_string(getpid()))
        continue;
      std::ifstream file(entry->path() / "environ", std::ios::binary); // empty for a zombie or another user's
      if (('\0' + string(std::istreambuf_iterator<char>(file), {})).find(mark) != string::npos)
        found |= !kill(std::stoi(pid), SIGKILL);
    }
    if (found)
      std::this_thread::sleep_for(20ms);
  }
}

bool resources_available(int memory, int disk, int load) {
  if (disk && fs::space(home).available / 1048576 < unsigned(disk))
    return false;
  if (memory) {
    std::ifstream in("/proc/meminfo");
    string key, unit;
    size_t kb;
    bool enough = false;
    while (in >> key >> kb >> unit)
      if (key == "MemAvailable:") {
        enough = kb / 1024 >= unsigned(memory);
        break;
      }
    if (!enough)
      return false;
  }
  double current;
  return !load || (getloadavg(&current, 1) == 1 && current < load);
}

struct Config {
  Client client;
  Row claim;
  Args cmd, check;
  string save;
  string mailbox, target;
  string remote; // empty for workers that keep their results locally
  bool merge;
  int timeout, idle;
};

Args tmux(const string &label, Args args) {
  Args cmd{"tmux", "-L", label, "-f", "/dev/null"};
  cmd.insert(cmd.end(), args.begin(), args.end());
  return cmd;
}

enum class Outcome { Failed, Review, Completed, Stopped };
string status_name(Outcome s) {
  switch (s) {
    case Outcome::Failed: return "failed";
    case Outcome::Review: return "review";
    case Outcome::Completed: return "completed";
    case Outcome::Stopped: return "stopped";
  }
  fail("unknown outcome");
}

struct Attempt {
  const Config &cfg;
  Row job;
  const bool open; // in a terminal, for a person
  const bool folder; // in the project folder itself. What happens to Git there is up to the agent
  Client lease;
  fs::path dir, tree, log;
  std::atomic_bool cancelled = false;
  std::atomic_bool blocked = false;
  std::mutex control;
  std::unique_ptr<Process> child;
  // Offline: the coordinator cannot be reached and the agent works on alone.
  std::atomic_bool timed_out = false, replaced = false, offline = false;
  // Bytes from offset that were sent without seeing an answer.
  size_t offset = 0, unanswered = 0;
  bool collected = false;
  string memo, start; // the commit it goes on from
  string turn, topic; // what the coordinator knows, see look()
  Outcome state = Outcome::Failed;
  string detail;
  Attempt(const Config &c, Row row)
      : cfg(c), job(std::move(row)), open(job["interactive"] == "1"), folder(job["worktree"] == "0"), lease(c.client),
        dir(home / "runs" / job.at("session")), tree(folder ? fs::current_path() : dir / "work"), log(dir / "output") {
    lease.token = job.at("token");
    lease.worker = c.claim.at("worker");
  }
  void note(const string &text) const {
    std::cerr << "worker: job " + job.at("id") + ": " + text + "\n" << std::flush;
  }
  void lost_contact(const std::exception &e) {
    if (!offline.exchange(true))
      note(string("coordinator unreachable, the job continues: ") + e.what());
  }
  string beat(Row data = {}) {
    auto status = lease.ask("beat", std::move(data)).at(0).at("status");
    if (status != "running" && status != "blocked")
      cancelled = true; // stopped, or closed
    return status;
  }
  void upload(bool drain = true) {
    std::ifstream f(log, std::ios::binary);
    if (!f)
      return;
    f.seekg(offset);
    auto end = fs::file_size(log);
    if (offset >= end)
      return;
    string buf(log_batch, 0);
    auto deadline = Clock::now() + 200ms;
    // The coordinator may have saved a chunk whose reply was lost. It accepts
    // the same bytes again, but not a different chunk at the same offset.
    while (offset < end && f.read(buf.data(), unanswered ? unanswered : buf.size()).gcount()) {
      size_t n = f.gcount();
      // Keep a partial credential for the next read, even across upload calls.
      for (auto key : {"mail", "token"}) {
        const auto &secret = job.at(key);
        require(!secret.empty(), "missing credential");
        for (size_t pos = 0; (pos = buf.find(secret, pos)) != string::npos &&
             pos + secret.size() <= n; pos += secret.size())
          buf.replace(pos, secret.size(), secret.size(), '*');
        if (!unanswered && (!drain || offset + n < end)) {
          for (auto len = std::min(n, secret.size()-1); len; --len)
            if (!buf.compare(n-len, len, secret, 0, len)) {
              n -= len;
              break;
            }
        }
      }
      if (!n)
        break;
      unanswered = n;
      beat({{"offset", to_string(offset)}, {"chunk", hex(buf.substr(0, n))}});
      unanswered = 0;
      offset += n;
      if (n < size_t(f.gcount())) {
        f.clear();
        f.seekg(offset);
      }
      if (cancelled || quitting || (!drain && (blocked || Clock::now() >= deadline)))
        break;
    }
  }
  // Logs of a running job can wait for the connection.
  void stream(bool drain) {
    if (offline)
      return;
    try {
      upload(drain);
    } catch (const Offline &e) {
      lost_contact(e);
    }
  }
  bool stop() const { return cancelled || quitting; }
  // Only ordered control replies may change pause state. Upload replies
  // can arrive out of order and must never clear a human hold.
  bool refresh() {
    std::lock_guard lock(control);
    string status;
    try {
      status = beat();
    } catch (const Offline &e) {
      lost_contact(e);
      return !blocked; // the last instruction still holds
    }
    if (offline.exchange(false))
      note("coordinator reachable again");
    bool pause = status == "blocked";
    if (pause != blocked && !stop()) {
      if (child)
        child->pause(pause);
      if (open) {
        if (pause)
          require(bool(std::ofstream(dir / "paused")), "cannot pause terminal");
        else
          fs::remove(dir / "paused");
      }
      blocked = pause;
    }
    return status == "running";
  }
  // An agent only starts on a fresh answer: a retry may have replaced this
  // attempt. Saving finished work needs no permission from the coordinator.
  bool ready(bool fresh = false) {
    while (!stop()) {
      bool running = refresh(), wait = fresh && offline;
      if (running && !wait)
        return !stop();
      if (!blocked && !wait)
        return false;
      std::this_thread::sleep_for(500ms);
    }
    return false;
  }
  int command(const Args &args, bool tty, const fs::path &output) {
    Environment vars{{"ORC_BIN", exe},
                     {"ORC_HOME", home},
                     {"ORC_ID", job["id"]},
                     {"ORC_AGENT", job["agent"]},
                     {"ORC_CHAT", open ? "1" : "0"},
                     {"ORC_RESUME", again() ? "1" : "0"},
                     {"ORC_MODEL", job["model"]},
                     {"ORC_AUTO", job["auto"] == "1" ? "1" : "0"},
                     {"ORC_BRANCH", job["branch"]},
                     {"ORC_USAGE_FILE", (dir / "tokens").string()},
                     {"ORC_PROJECT", lease.project},
                     {"ORC_MAIL", job["mail"]},
                     {"ORC_CONNECT", cfg.mailbox},
                     {"ORC_PROMPT", prompt()},
                     {"ORC_RUN", job["run"]},
                     {"ORC_RUN_DIR", dir.string()}};

    string label = job["session"];
    struct Session {
      Attempt &run;
      string label;
      ~Session() {
        {
          std::lock_guard lock(run.control);
          run.child.reset();
        }
        try {
          if (!label.empty()) {
            // Let the pane supervisor reap even a stopped foreground job.
            std::ofstream(run.dir / "stop").put('1');
            for (int i = 0; i < 50 && !fs::exists(run.dir / "done"); ++i)
              std::this_thread::sleep_for(10ms);
            exec(tmux(label, {"kill-server"}));
            fs::remove(run.dir / "ready");
          }
          end_leftovers(run.job["mail"]);
        } catch (...) {
        }
      }
    } session{*this, {}};
    if (tty) {
      exec(tmux(label, {"kill-server"})); // of a worker that was killed
      std::ofstream file(dir / "argv", std::ios::binary);
      for (auto &a : args)
        file << a << '\0';
      file.close();
      require(bool(file), "cannot save arguments");
      Process start(tmux(label, {"new-session", "-d", "-s", label, "-x", "120", "-y", "40", exe,
                                 "_pane", dir, ";", "set-option", "-w", "remain-on-exit", "on",
                                 ";", "set-option", "-s", "set-clipboard", "on"}), // so an agent can copy to your clipboard
                    tree, vars, dir / "tmux");
      require(start.wait() == 0, "tmux startup failed");
      session.label = label;
      std::ofstream(dir / "ready").put('1');
    } else {
      std::lock_guard lock(control);
      if (stop())
        return 130;
      child = std::make_unique<Process>(args, tree, vars, output);
      if (blocked)
        child->pause(true);
    }
    auto next = Clock::now();
    auto delay = 5ms;
    while (!stop()) {
      if (!tty) {
        std::lock_guard lock(control);
        if (auto rc = child->poll()) {
          child.reset();
          return *rc;
        }
      } else if (fs::exists(dir / "done")) {
        int code = -1;
        std::ifstream(dir / "done") >> code;
        if (code >= 0)
          return code;
      }
      if (Clock::now() >= next) {
        stream(false);
        if (tty) {
          std::istringstream now(checked(tmux(label, {"display-message", "-p", "#{pane_dead} #{session_attached} #{window_activity} #{pane_title}"})));
          int dead = 0, people = 0;
          std::time_t active = 0;
          now >> dead >> people >> active;
          require(!dead || fs::exists(dir / "done"), "terminal disappeared");
          // Nobody is here and the agent does nothing. Free its memory, the conversation stays.
          if (cfg.idle && !people && std::time(nullptr) - active >= cfg.idle)
            return 0;
          string title;
          std::getline(now >> std::ws, title);
          look(title);
        }
        next = Clock::now() + (tty ? 2s : 1s);
      }
      std::this_thread::sleep_for(delay);
      delay = std::min(delay * 2, 100ms);
    }
    return 130;
  }
  // A run that is opened again goes on. It must not start on its task once more.
  bool again() { return !job["current"].empty(); }
  string prompt() { return again() ? job["say"] : job["prompt"]; }
  // Agents show in the title of their terminal if they work or wait for you. Their file in
  // scripts/agents says how, and job.sh saves that: two patterns, and one for the topic.
  void look(const string &title) {
    std::ifstream file(dir / "title");
    string busy, ready, about;
    if (!std::getline(file, busy) || !std::getline(file, ready) || !std::getline(file, about) || busy.empty())
      return;
    string now, what = topic;
    try {
      std::smatch found;
      now = std::regex_search(title, std::regex(busy)) ? "working" : std::regex_search(title, std::regex(ready)) ? "yours" : "";
      if (std::regex_search(title, found, std::regex(about)) && found.size() > 1)
        what = clip(found[1], 200);
    } catch (const std::regex_error &e) {
      note(string("cannot read the title of the terminal: ") + e.what());
      fs::remove(dir / "title");
      return;
    }
    if (now == turn && what == topic)
      return;
    try {
      beat({{"turn", now}, {"topic", what}});
      turn = now;
      topic = what;
    } catch (const Offline &e) {
      lost_contact(e);
    }
  }
  // Merge a newer commit into the work, so that the agent can sort out the conflicts in its
  // files. They are committed with their marks, and orc merge refuses those until they are gone.
  void absorb() {
    const auto &onto = job["onto"];
    if (onto.empty())
      return;
    require(is_commit(onto), "invalid commit to merge");
    const Args quiet{"-c", "core.hooksPath=/dev/null", "-c", "commit.gpgsign=false"};
    auto run = [&](Args args) {
      args.insert(args.begin(), quiet.begin(), quiet.end());
      args.insert(args.begin(), {"git", "-C", tree});
      return exec(args);
    };
    if (run({"cat-file", "-e", onto + "^{commit}"}).code)
      fetch_commit(cfg.remote, onto);
    commit_work(tree, job["branch"], message(), true);
    if (!run({"merge-base", "--is-ancestor", onto, "HEAD"}).code)
      return;
    const string title = "Merge " + onto.substr(0, 12) + " into " + (job["policy"] == "chat" ? "chat " : "job ") + job["id"];
    const auto merged = run({"merge", "-q", "--no-ff", "-m", title, onto});
    if (!merged.code)
      return;
    const auto head = run({"rev-parse", "--git-path", "MERGE_HEAD"}).out;
    require(fs::exists(tree / head.substr(0, head.find('\n'))), "cannot merge " + onto + ": " + merged.out + merged.error);
    commit_work(tree, job["branch"], title + ", with conflicts", true);
  }
  void checkout() {
    if (again()) {
      if (!fs::exists(tree / ".git")) // its files were cleaned up
        git(".", {"worktree", "add", "-q", "-f", tree, job["branch"]});
      return;
    }
    const auto &base = job.at("base");
    require(is_commit(base), "invalid base");
    if (exec({"git", "cat-file", "-e", base + "^{commit}"}).code) {
      require(!cfg.remote.empty(), "missing base " + base + ", fetch on worker before retry");
      fetch_commit(cfg.remote, base);
    }
    git(".", {"worktree", "add", "-q", "-b", job["branch"], tree, base});
    require(clean(tree), "new worktree dirty");
  }
  static bool clean(const fs::path &path) {
    return git(path, {"status", "--porcelain", "--untracked-files=all"}).empty();
  }
  // Some agents work on a copy elsewhere. --save brings their files back, however they ended.
  void collect() {
    if (cfg.save.empty() || collected)
      return;
    const auto said = dir / "save";
    require(!Process({"sh", "-c", cfg.save}, tree, {}, said).wait(cancel_git), "cannot save the agent's files, see " + said.string());
    collected = true;
  }
  void execute() {
    if (folder) {
      require(cfg.save.empty(), "agents of this worker only get private copies, so it has no project folder");
      require(!exec({"git", "rev-parse", "--verify", "--quiet", "HEAD"}).code,
              "the project folder is not on this machine, choose another one with --machine");
      std::ofstream(dir / "folder") << tree.string() << '\n';
    } else
      checkout();
    auto g = [&](Args a) { return git(tree, a); };
    start = g({"rev-parse", "HEAD"});
    if (!ready(true))
      return;
    if (!folder)
      absorb();
    auto args = cfg.cmd;
    for (auto &a : args)
      if (a == "{prompt}")
        a = prompt();
      else if (a == "--prompt={prompt}")
        a = "--prompt=" + prompt();
    int rc = command(args, open, log);
    int limit = 0;
    if (rc && std::ifstream(dir / "oom-gib") >> limit && limit > 0) {
      detail = "Out of memory (limit " + to_string(limit) + " GiB), exit " + to_string(rc);
      return;
    }
    if (open && rc == 130)
      rc = 0; // Ctrl-C is a usual way to leave a terminal
    stream(true);
    detail = "exit " + to_string(rc);
    if (rc == 137)
      detail += " (possible SIGKILL, cause unconfirmed)";
    if (rc || stop()) {
      if (!stop())
        detail += held(dir / "hold");
      return;
    }
    if (!ready())
      return;
    if (folder) {
      state = Outcome::Completed;
      return;
    }
    detail = "prepare commit";
    collect();
    // An agent that committed its work itself still gets its report into Git.
    commit_work(tree, job["branch"], message(), false, !open && g({"rev-parse", "HEAD"}) != start);
    auto candidate = g({"rev-parse", "HEAD"});
    const bool changed = candidate != start;
    state = changed ? Outcome::Review : Outcome::Completed;
    detail = changed ? "changes retained for review" : "exit 0";
    // A resumed chat can still have an unpublished commit from an earlier failed push.
    if (!cfg.remote.empty() && (changed || candidate != job["base"])) {
      if (!ready())
        return;
      detail = push_work(cfg.remote, tree, job["branch"], candidate)
                   ? "pushed " + job["branch"] + " for review"
                   : "push failed, changes retained for review";
    }
    if (!changed || open || !cfg.merge || !ready())
      return;
    require(!cfg.check.empty(), "no check configured");
    require(clean(tree), "dirty candidate");
    require(g({"merge-base", job["base"], candidate}) == job["base"], "not a fast-forward");
    require(command(cfg.check, false, dir / "check") == 0, "check failed, see check log");
    std::lock_guard lock(integration);
    require(clean(tree) && g({"rev-parse", "HEAD"}) == candidate, "candidate changed during check");
    require(git(".", {"symbolic-ref", "HEAD"}) == cfg.target &&
                git(".", {"rev-parse", "HEAD"}) == job["base"],
            "target moved");
    require(clean("."), "target dirty");
    require(!stop() && beat() == "running", "integration not authorized");
    git(".", {"merge", "--ff-only", "--no-overwrite-ignore", candidate});
    require(git(".", {"rev-parse", "HEAD"}) == candidate, "verify target manually");
    state = Outcome::Completed;
    detail = "integrated " + candidate;
  }
  // Commit what an unfinished job left behind. The program is already gone, so
  // this must work without its cooperation and despite a cancelled run.
  void preserve(const string &why) {
    if (folder || !fs::exists(tree / ".git"))
      return;
    std::atomic_bool expired = false;
    std::jthread timer([&](std::stop_token token) {
      std::mutex mutex;
      std::unique_lock lock(mutex);
      std::condition_variable_any().wait_for(lock, token, cfg.save.empty() ? 20s : 50s, [] { return false; });
      expired = !token.stop_requested();
    });
    struct Guard {
      const std::atomic_bool *old = cancel_git;
      ~Guard() { cancel_git = old; }
    } guard;
    cancel_git = &expired;
    try {
      collect();
      commit_work(tree, job["branch"], message(open ? "" : why + ", INCOMPLETE work"), true);
      const auto now = git(tree, {"rev-parse", "HEAD"});
      if (open && state == Outcome::Stopped)
        state = now == start ? Outcome::Completed : Outcome::Review; // a person left it like this
      if (now != job["base"]) {
        detail += (open ? ", work committed to " : ", INCOMPLETE work committed to ") + job["branch"];
        if (!cfg.remote.empty() && !push_work(cfg.remote, tree, job["branch"], "HEAD"))
          detail += ", push failed";
      }
    } catch (const std::exception &e) {
      detail += string(", work NOT committed and left in the worktree: ") + e.what();
    }
  }
  // What the agent reported goes into the commit, so that the reason stays with the code.
  string message(const string &why = {}) {
    string said;
    if (std::ifstream file(dir / "memo", std::ios::binary); file && !open)
      said = shortened({std::istreambuf_iterator<char>(file), {}});
    if (!open && !offline)
      try {
        if (auto text = wrote(); !text.empty())
          said = text;
      } catch (const std::exception &) {
        // The commit matters more. The report still arrives with the result.
      }
    std::istringstream lines(job["prompt"]);
    string title;
    while (title.find_first_not_of("# \t\r") == string::npos && std::getline(lines, title))
      ;
    title.erase(0, std::min(title.size(), title.find_first_not_of("# \t")));
    if (title.size() > 72)
      title = clip(title, 69) + "...";
    if (title.empty())
      title = (job["policy"] == "chat" ? "Chat " : "Job ") + job["id"];
    return title + (why.empty() ? "" : " (" + why + ")") + "\n\n" + said + "\n\nOrc: " + lease.project + "/" + job["id"];
  }
  string wrote() { return lease.ask("beat", {{"report", "1"}}).at(0).at("memo"); }
  static string shortened(const string &text) {
    return text.size() > 60000 ? clip(text, 60000) + "\n[Orc: message truncated]" : text;
  }
  // The agent's last message becomes the memo, word for word, unless it wrote one.
  void report() {
    if (memo.find_first_not_of(" \t\r\n") == string::npos)
      return;
    try {
      std::ofstream(dir / "memo", std::ios::binary) << memo;
      if (wrote().empty())
        Client{cfg.mailbox, lease.project, job["mail"], {}}.ask("memo", {{"body", shortened(memo)}});
    } catch (const Offline &) {
      throw;
    } catch (const std::exception &e) {
      detail += string(", memo not sent (") + e.what() + "), see the memo file";
    }
  }
  void run() {
    fs::create_directories(dir);
    // An earlier attempt that lost its coordinator may still be ending here. maintenance.py locks it too.
    Reservation mine{::open(dir.c_str(), O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC)};
    for (int i = 0; flock(mine.fd, LOCK_EX | LOCK_NB); ++i) {
      require(i < 300, "the files of this run are in use");
      std::this_thread::sleep_for(100ms);
    }
    for (auto old : {"argv", "done", "hold", "kept", "oom-gib", "paused", "ready", "result", "stop"})
      fs::remove(dir / old);
    if (open && fs::exists(log)) // of the job that is opened, and already sent
      offset = fs::file_size(log);
    const int timeout = open ? 0 : cfg.timeout;
    const auto deadline = Clock::now() + std::chrono::seconds(timeout);
    std::jthread monitor([&](std::stop_token token) {
      std::mutex mutex;
      std::unique_lock lock(mutex);
      std::condition_variable_any wake;
      while (!token.stop_requested()) {
        auto next = Clock::now() + (lease.host.empty() ? 1s : 4s);
        wake.wait_until(lock, token, timeout ? std::min(deadline, next) : next, [] { return false; });
        if (token.stop_requested())
          return;
        if (quitting) {
          cancelled = true;
          return;
        }
        if (timeout && Clock::now() >= deadline) {
          timed_out = true;
          cancelled = true;
          return;
        }
        try {
          refresh();
        } catch (const std::exception &e) {
          note(e.what());
          replaced = true;
          cancelled = true;
          return;
        }
      }
    });
    try {
      struct Guard {
        explicit Guard(const std::atomic_bool &flag) { cancel_git = &flag; }
        ~Guard() { cancel_git = nullptr; }
      } guard(cancelled);
      execute();
    } catch (const std::exception &e) {
      detail = detail.empty() ? e.what() : detail + ": " + e.what();
    }
    monitor.request_stop();
    monitor.join();
    if (timed_out || replaced) {
      state = Outcome::Failed;
      detail = timed_out ? "job timeout after " + to_string(cfg.timeout) + " seconds"
                         : "the coordinator ended this attempt";
    } else if (stop()) {
      state = Outcome::Stopped;
      detail = "worker interrupted or stop requested";
    }
    if (state == Outcome::Failed || state == Outcome::Stopped)
      preserve(status_name(state));
    detail += " on " + lease.worker + " in " + dir.string();
    if (std::ifstream left(dir / "memo", std::ios::binary); left && !replaced)
      memo.assign(std::istreambuf_iterator<char>(left), {}); // from the job script
    if (!lease.host.empty() && !replaced)
      keep();
    deliver(status_name(state), true);
  }
  // The result as a file, so that it survives an outage and a worker restart.
  fs::path kept() const { return dir / "result"; }
  void keep() const {
    Row row{{"state", status_name(state)}, {"detail", detail}, {"memo", memo},
            {"offset", to_string(offset)}, {"unanswered", to_string(unanswered)},
            {"project", lease.project}, {"worker", lease.worker}};
    for (auto key : {"id", "run", "session", "mail", "token"})
      row[key] = job.at(key);
    save(kept(), json(row));
  }
  // Safe to repeat from any point. While offline, wait for the connection.
  void deliver(const string &outcome, bool patient) {
    bool reported = false;
    auto pause = 500ms;
    for (;;) {
      try {
        if (!reported) {
          if (!replaced)
            beat(); // renews a lost lease, which the memo needs
          report();
          upload();
          reported = true;
        }
        Row result{{"status", outcome}, {"detail", detail}};
        int input, output;
        std::error_code error;
        if (fs::is_regular_file(dir / "tokens", error)) {
          std::ifstream tokens(dir / "tokens");
          if (tokens >> input && std::isspace(tokens.peek()) && tokens >> output && input >= 0 && output >= 0 &&
              (tokens >> std::ws).eof()) {
            result["input_tokens"] = to_string(input);
            result["output_tokens"] = to_string(output);
          }
        }
        lease.ask("finish", result);
        fs::remove(kept());
        return;
      } catch (const Offline &e) {
        if (!patient || quitting) {
          note(string("result kept, the next worker start delivers it: ") + e.what());
          return;
        }
        lost_contact(e);
      } catch (const Superseded &) {
        fs::remove(kept());
        throw;
      }
      for (auto waited = 0ms; waited < pause && !quitting; waited += 100ms)
        std::this_thread::sleep_for(100ms);
      pause = std::min(pause * 2, 5000ms);
    }
  }
};
// Results an earlier worker with this name could not deliver.
std::vector<Row> kept_results(const Config &cfg) {
  std::vector<Row> found;
  if (cfg.client.host.empty() || !fs::is_directory(home / "runs"))
    return found;
  for (auto &run : fs::directory_iterator(home / "runs")) {
    std::ifstream file(run.path() / "result", std::ios::binary);
    if (!file)
      continue;
    try {
      auto row = parse(string(std::istreambuf_iterator<char>(file), {}));
      if (row.at("project") == cfg.client.project && row.at("worker") == cfg.claim.at("worker") &&
          run.path().filename() == row.at("session")) {
        // Validate before constructing an Attempt on the delivery thread.
        for (auto key : {"id", "run", "mail", "token"})
          require(row.contains(key) && !row.at(key).empty(), "invalid saved result");
        found.push_back(std::move(row));
      }
    } catch (const std::exception &e) {
      std::cerr << "worker: unreadable result in " << run.path() << ": " << e.what() << '\n';
    }
  }
  return found;
}
void deliver_kept(const Config &cfg, const std::vector<Row> &results, bool patient) {
  for (const auto &row : results) {
    if (quitting)
      return;
    Attempt old(cfg, row);
    try {
      old.detail = row.at("detail");
      old.memo = row.at("memo");
      old.offset = std::stoull(row.at("offset"));
      // This is passed directly to read() on a fixed-size upload buffer.
      old.unanswered = size_t(number(row.at("unanswered"), 0, int(log_batch)));
      old.deliver(row.at("state"), patient);
    } catch (const Superseded &) {
      old.note("result not needed any more, the work stays on its branch");
    } catch (const std::exception &e) {
      old.note(string("cannot deliver the kept result: ") + e.what());
    }
  }
}
// An archived chat needs no files, because its branch can bring them back. maintenance.py
// decides if everything is saved, and removes them. If not, the chat says what is in the way.
void tidy_archived(const Client &c, const fs::path &tool, std::map<string, Clock::time_point> &later) {
  static const std::regex session("orc-([0-9]+)-[0-9]+-[0-9a-f]{20}");
  const Args common{"rev-parse", "--path-format=absolute", "--git-common-dir"};
  if (!fs::is_directory(home / "runs"))
    return;
  for (auto &run : fs::directory_iterator(home / "runs")) {
    const string label = run.path().filename();
    const auto tree = run.path() / "work";
    std::smatch id;
    if (quitting)
      return;
    if (!std::regex_match(label, id, session) || !fs::exists(tree / ".git") || Clock::now() < later[label])
      continue;
    later[label] = Clock::now() + 1h; // for what cannot be archived soon, or not removed
    std::error_code none;
    if (const auto last = fs::last_write_time(run.path() / "kept", none); !none && fs::file_time_type::clock::now() - last < 1h)
      continue; // a worker before this one looked already
    try {
      if (git(tree, common) != git(".", common))
        continue; // of another project
      const auto task = c.ask("show", {{"id", id[1]}}).at(0);
      if (task.at("session") != label || task.at("policy") != "chat")
        continue;
      if (task.at("status") != "completed" || task.at("run_status") == "running") {
        later.erase(label);
        continue;
      }
      const auto said = exec({"env", "ORC_BIN=" + exe.string(), "python3", tool, "--home", home, "clean", "--archived", label, "--apply"});
      if (!fs::exists(tree)) {
        later.erase(label);
        fs::remove(run.path() / "kept");
        std::cerr << "worker: chat " << id[1] << " is archived, removed its worktree\n";
        continue;
      }
      std::cerr << "worker: chat " << id[1] << " is archived, but its worktree stays: " << said.out << said.error << std::flush;
      string before, why;
      std::getline(std::ifstream(run.path() / "kept"), before);
      if (const auto at = said.out.find(": has "); at != string::npos) // else such as a program that still uses it
        why = said.out.substr(at + 2, said.out.find('\n', at) - at - 2);
      if (!why.empty() && why != before)
        c.ask("send", {{"id", id[1]}, {"body", "The worktree of this archived chat stays, because it " + why + "\n" + tree.string()}});
      std::ofstream(run.path() / "kept") << (why.empty() ? before : why) << '\n';
    } catch (const std::exception &e) {
      later[label] = Clock::now() + 5min;
      std::cerr << "worker: cannot tidy chat " << id[1] << ": " << e.what() << std::endl;
    }
  }
}
} // namespace
void commit_work(const fs::path &tree, const string &branch, const string &message, bool rescue, bool empty) {
  // Repository hooks and signing prompts must not block a rescue commit.
  auto run = [&](Args args) {
    if (rescue)
      args.insert(args.begin(), {"-c", "core.hooksPath=/dev/null", "-c", "commit.gpgsign=false"});
    return git(tree, args);
  };
  require(run({"rev-parse", "--symbolic-full-name", "HEAD"}) == "refs/heads/" + branch, "the agent switched branches");
  if (run({"status", "--porcelain", "--untracked-files=all"}).empty() && !empty)
    return;
  if (rescue) // a killed Git process leaves its lock behind
    fs::remove(tree / run({"rev-parse", "--git-path", "index.lock"}));
  run({"add", "-A", "--", "."});
  run({"commit", "-q", "--allow-empty", "--cleanup=whitespace", "-m", message});
}
int pane(Args input) {
  require(input.size() == 2 && !env("ORC_MAIL").empty(), "invalid pane");
  fs::path dir = input[1];
  for (int i = 0; !fs::exists(dir / "ready"); ++i) {
    require(i < 1000, "startup timeout");
    std::this_thread::sleep_for(20ms);
  }
  Args args;
  string a;
  std::ifstream f(dir / "argv", std::ios::binary);
  while (std::getline(f, a, '\0'))
    args.push_back(a);
  int rc = 127;
  try {
    // tmux resumes a stopped pane leader. Supervise a separate foreground
    // group here so only its unreaped parent ever signals that group.
    std::signal(SIGHUP, [](int) { quitting = true; });
    auto stopped = [&] { return quitting || fs::exists(dir / "stop"); };
    while (!stopped() && fs::exists(dir / "paused"))
      std::this_thread::sleep_for(30ms);
    if (stopped())
      return 130;
    Process job(args, fs::current_path(), {}, {}, true, true, -1, true);
    bool paused = false;
    rc = 130;
    while (!stopped()) {
      if (auto code = job.poll()) {
        rc = *code;
        break;
      }
      bool requested = fs::exists(dir / "paused");
      if (requested != paused) {
        job.pause(requested);
        paused = requested;
      }
      std::this_thread::sleep_for(30ms);
    }
  } catch (const std::exception &e) {
    std::cerr << e.what() << std::endl;
  }
  std::ofstream(dir / "done.tmp") << rc;
  fs::rename(dir / "done.tmp", dir / "done");
  return rc;
}
void worker(Client c, Options o) {
  share_ssh = false;
  bool once = o.flag("--once");
  // Keep going until nothing is queued, then exit.
  bool drain = o.flag("--drain");
  int slots = number(o.get("--concurrency", "1"), 1, 128);
  const int limit = number(o.get("--machine-slots", env("ORC_MACHINE_SLOTS", "0")), 0, 128);
  const int gpu = number(o.get("--gpu-slots", env("ORC_GPU_SLOTS", "0")), 0, 128);
  const int memory = number(env("ORC_MIN_FREE_MIB", "0"), 0);
  const int disk = number(env("ORC_MIN_DISK_MIB", "0"), 0);
  const int load = number(env("ORC_MAX_LOAD", "0"), 0);
  Config cfg{};
  cfg.client = c;
  cfg.timeout = number(o.get("--timeout", env("ORC_JOB_TIMEOUT", "0")), 0, 604800);
  cfg.idle = number(env("ORC_CHAT_IDLE", "3600"), 0);
  cfg.cmd = o.cmd;
  cfg.merge = o.flag("--auto-merge");
  const bool push = o.flag("--push");
  cfg.mailbox = o.get("--mailbox", c.host);
  require(!push || (!cfg.merge && c.host.empty()), "--push needs a local worker without --auto-merge");
  cfg.remote = push ? "origin" : worker_repository(c);
  if (!c.host.empty()) {
    require(!cfg.merge, "remote integration requires local review");
    name(cfg.mailbox);
  }
  cfg.claim = {{"worker", name(o.get("--name", "local"))},
               {"agent", o.get("--agent", "default")},
               {"tags", o.get("--tags")},
               {"slots", to_string(slots)},
               {"interactive", "0"},
               {"chats", o.flag("--chats") ? "1" : "0"},
               // A dot stands for the coordinator's own machine
               {"host", o.get("--host", c.host.empty() ? "." : "")}};
  cfg.save = o.get("--save");
  const bool join = o.flag("--join");
  auto check = o.get("--check");
  if (!check.empty()) {
    cfg.check.push_back(check);
    while (std::find(o.args.begin(), o.args.end(), "--check-arg") != o.args.end())
      cfg.check.push_back(o.get("--check-arg"));
  }
  o.done();
  if (join) {
    // Only say what this machine offers, so that jobs can be queued for it.
    cfg.claim["jobs"] = cfg.claim["chats"] = "0";
    c.ask("claim", cfg.claim);
    return;
  }
  require(!cfg.cmd.empty(), "expected -- PROGRAM ARGS");
  fs::current_path(checkout_root());
  if (cfg.merge)
    cfg.target = git(".", {"symbolic-ref", "HEAD"});
  std::signal(SIGINT, [](int) { quitting = true; });
  std::signal(SIGTERM, [](int) { quitting = true; });
  std::atomic_bool errors = false;
  const bool chats = cfg.claim["chats"] == "1";
  auto attempt = [&](const Row &job) {
    try {
      Attempt(cfg, job).run();
    } catch (const std::exception &e) {
      std::cerr << "worker: " << e.what() << '\n';
      errors = true;
    }
  };
  // Look before new jobs start, so that only leftovers are found.
  std::jthread delivery;
  if (auto results = kept_results(cfg); !results.empty())
    delivery = std::jthread([&cfg, results, patient = !once && !drain] { deliver_kept(cfg, results, patient); });
  std::jthread tidying;
  const int tidy = number(env("ORC_TIDY_SECONDS", "60"), 0);
  const auto tool = helper("maintenance.py");
  if (chats && tidy && !once && !drain && !tool.empty())
    tidying = std::jthread([c, tool, tidy] {
      std::map<string, Clock::time_point> later;
      while (!quitting) {
        for (auto next = Clock::now() + std::chrono::seconds(tidy); !quitting && Clock::now() < next;)
          std::this_thread::sleep_for(100ms);
        try {
          if (!quitting)
            tidy_archived(c, tool, later);
        } catch (const std::exception &e) {
          std::cerr << "worker: cannot look for archived chats: " << e.what() << std::endl;
        }
      }
    });
  // This thread asks for work. Every job and chat runs on a thread of its own.
  std::atomic_int busy = 0;
  std::vector<std::future<void>> running;
  auto pause = 2s;
  for (int asked = 0; !quitting && !(once && asked == slots); ++asked) {
    const int before = busy;
    std::erase_if(running, [](auto &job) { return job.wait_for(0s) == std::future_status::ready; });
    try {
      auto slot = std::make_shared<Reservation>(), accelerator = std::make_shared<Reservation>();
      auto offer = cfg.claim;
      bool available = resources_available(memory, disk, load);
      // A person mostly thinks, so a chat opens while every slot is busy.
      if (available && (before >= slots || !slot->acquire("slot", limit))) {
        available = chats;
        offer["jobs"] = "0";
      }
      if (available && gpu && !accelerator->acquire("gpu", gpu))
        offer["gpu_busy"] = "1";
      auto jobs = available ? c.ask("claim", offer) : Rows{};
      pause = 2s;
      if (!jobs.empty()) {
        const auto &job = jobs.front();
        const bool open = job.at("interactive") == "1";
        const auto tags = "," + job.at("tags") + ",";
        if (open)
          slot.reset();
        if (open || (tags.find(",gpu,") == string::npos && tags.find(",cuda,") == string::npos))
          accelerator.reset();
        busy += !open;
        running.push_back(std::async(std::launch::async, [&, job, open, slot, accelerator]() mutable {
          attempt(job);
          slot.reset();
          accelerator.reset();
          busy -= !open;
        }));
        continue;
      }
    } catch (const std::exception &e) {
      std::cerr << "worker: " << e.what() << '\n';
      errors = true;
      pause = std::min(pause * 2, 10s); // the connection may be down for long
    }
    if (once || (drain && !before))
      break;
    // Ask again soon, or at once when a job has ended.
    for (auto next = Clock::now() + pause; !quitting && busy == before && Clock::now() < next;)
      std::this_thread::sleep_for(100ms);
  }
  running.clear(); // waits for them
  if (chats && tidy && drain && !quitting && !tool.empty()) { // on a server a timer starts it every minute
    std::map<string, Clock::time_point> later;
    tidy_archived(c, tool, later);
  }
  if (delivery.joinable())
    delivery.join();
  require(!errors, "worker request failed");
}
} // namespace orc
