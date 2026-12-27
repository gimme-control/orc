// A session's terminal. It is a tmux on the machine where its agent runs.
#include "orc.hpp"
#include <unistd.h>

namespace orc {
namespace {
bool agreed(const string &id) {
  std::cout << "Job " << id << " is working by itself. Attaching stops it and opens the same conversation for you.\n"
            << "It does not go on by itself afterwards. To only watch: orc watch " << id
            << "\nStop it and open the conversation? [y/N] " << std::flush;
  string answer;
  std::getline(std::cin, answer);
  if (answer == "y" || answer == "Y" || answer == "yes")
    return true;
  std::cout << "Nothing changed.\n";
  return false;
}
} // namespace

int join(const Client &c, const Row &t, bool watch) {
  const auto id = to_string(number(t.at("id"))), label = name(t.at("session"));
  auto host = t.at("host");
  if (host == "." && !c.host.empty()) // on the server, which does the rest
    return terminal({"ssh", "-tt", "-oServerAliveInterval=15", "--", c.host, ".local/bin/orc",
                     watch ? "watch" : "attach", id, "--project", project_name(c.project)});
  Args cmd{"tmux", "-L", label, "attach-session", "-t", "=" + label};
  if (watch)
    cmd.push_back("-r"); // read-only, so no key reaches the agent
  // Other machines only call out. Use a route given on this computer, never one from the job.
  const auto alias = env("ORC_ATTACH"), prefix = t.at("worker") + "=";
  if (host == ".")
    host.clear();
  else if (host.empty() && alias.starts_with(prefix))
    host = name(alias.substr(prefix.size()));
  if (!host.empty() && alias != "local") {
    require(alias == prefix + host, "remote attach requires trusted ORC_ATTACH=WORKER=ALIAS");
    cmd.insert(cmd.begin(), {"ssh", "-tt", name(host)});
    return terminal(cmd);
  }
  const auto dir = home / "runs" / label;
  // The claim comes before the checkout and the terminal.
  for (int i = 0; !fs::exists(dir / "ready"); ++i) {
    require(i < 50 || fs::exists(dir), "it is open on another computer, " + t.at("worker"));
    require(i < 150, "it did not start, see orc show " + id);
    std::this_thread::sleep_for(100ms);
  }
  const int rc = terminal(cmd);
  if (!exec({"tmux", "-L", label, "has-session"}).code) {
    if (!watch)
      std::cout << "The agent goes on without you. Return with orc attach " << id << ".\n";
    return rc;
  }
  if (watch)
    return 0; // it ended
  auto now = c.ask("show", {{"id", id}}).at(0);
  for (int i = 0; i < 120 && now.at("run_status") == "running"; ++i) {
    std::this_thread::sleep_for(250ms);
    now = c.ask("show", {{"id", id}}).at(0);
  }
  std::cout << (now.at("policy") == "chat" ? "Chat " : "Job ") << id << " is " << now.at("status")
            << ". Its files are saved on " << now.at("branch") << ".\n";
  return now.at("status") == "failed";
}

// Opens a session here, and starts its agent again when that has ended.
int attach(const Client &c, Row t, bool yes) {
  const Row job{{"id", t.at("id")}};
  const auto &id = job.at("id");
  auto until = [&](int seconds, auto done) {
    for (int i = 0; !done(); ++i) {
      if (i >= seconds * 4)
        return false;
      std::this_thread::sleep_for(250ms);
      t = c.ask("show", job).at(0);
    }
    return true;
  };
  require(t.at("policy") == "chat" || !t.at("run").empty(), "never ran");
  const bool live = t.at("run_status") == "running";
  if (live && t.at("interactive") == "1")
    return join(c, t, false);
  require(isatty(STDIN_FILENO) && isatty(STDOUT_FILENO), "attach needs a terminal");
  if (live) {
    if (!yes && !agreed(id))
      return 1;
    c.ask("stop", job);
    require(until(120, [&] { return t.at("run_status") != "running"; }), "the job did not stop in time, see orc show " + id);
  }
  const bool reopen = t.at("status") != "queued";
  if (reopen)
    t["status"] = c.ask("open", job).at(0).at("status");
  std::cout << "Waiting for the agent to start..." << std::endl;
  if (!until(20, [&] { return t.at("status") != "queued"; })) {
    if (reopen)
      c.ask("stop", job);
    fail(reopen ? "nothing was opened, because " + t.at("worker") + " does not answer"
                : "chat queued, check orc workers and retry orc attach " + id);
  }
  require(t.at("run_status") == "running", "it ended at once, see orc show " + id);
  return join(c, t, false);
}
} // namespace orc
