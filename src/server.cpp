// One server per computer, set by `orc login`. Each project then has a place there:
// a Git repository to push to, and a queue that starts its own workers.
#include "orc.hpp"
#include <unistd.h>

namespace orc {
namespace {
fs::path script(const string &file) {
  auto path = exe.parent_path().parent_path() / "share/orc/scripts" / file;
  require(fs::exists(path), "orc is not fully installed, missing " + path.string());
  return path;
}
string repository(const string &host, const string &project) {
  return name(host) + ":.local/state/orc-projects/" + project_name(project) + "/repo.git";
}
// Never ask for a password, whatever the repository's own SSH settings are.
Result git_ssh(Args args) {
  string command;
  for (const auto &word : ssh())
    command += (command.empty() ? "" : " ") + word;
  args.insert(args.begin(), {"env", "-u", "GIT_SSH", "-u", "GIT_SSH_COMMAND", "git", "-c", "core.sshCommand=" + command});
  return exec(args, cancel_git);
}
} // namespace

string server() {
  std::ifstream file(home / "server");
  string host;
  std::getline(file, host);
  return host.empty() ? "" : name(host);
}
bool hosted(const Client &c) { return !c.host.empty() && c.host == server(); }

// Where this machine keeps the projects it hosts for others.
fs::path project_home(const string &project) {
  return fs::path(env("HOME")) / ".local/state/orc-projects" / project_name(project) / "state";
}

int login(const string &host) {
  const auto old = server();
  if (host.empty()) {
    std::cout << (old.empty() ? "Not logged in. Projects run on this computer.\nTo use a server: orc login USER@SERVER"
                              : "Logged in to " + old)
              << '\n';
    return 0;
  }
  if (terminal({"bash", script("login.sh"), name(host), ORC_REVISION}))
    return 1;
  save(home / "server", host + "\n");
  // The same projects under a new address.
  if (!old.empty() && old != host && fs::exists(home / "routes"))
    for (auto &route : fs::directory_iterator(home / "routes")) {
      string at;
      std::ifstream(route.path()) >> at;
      if (at == old)
        save(route.path(), host + "\n");
    }
  std::cout << "Logged in to " << host << ". Now run orc init in each project." << '\n';
  return 0;
}

string first_commit() {
  auto roots = git(".", {"rev-list", "--max-parents=0", "HEAD"});
  return roots.substr(roots.rfind('\n') + 1);
}

// Before anything is saved here, so that a failure changes nothing.
void host_project(const string &project) {
  if (isatty(STDERR_FILENO))
    std::cerr << "Setting up " << project << " on " << server() << "...\n";
  auto cmd = ssh();
  cmd.insert(cmd.end(), {server(), "bash", ".local/share/orc/scripts/project.sh", project, first_commit()});
  auto done = exec(cmd);
  if (done.code == 3)
    fail("name taken: " + project);
  require(!done.code, "cannot set up the project on " + server() + ": " + done.error + done.out);
}

// The remote job starts from this commit, whether or not it was ever pushed elsewhere.
void send_commit(const string &project, const string &commit) {
  const auto remote = repository(server(), project);
  auto push = [&] { return git_ssh({"push", "-q", "--no-verify", remote, commit + ":refs/orc/base/" + commit}); };
  auto done = push();
  // Another job may send the same commit at the same moment.
  if (done.code && done.error.find("cannot lock ref") != string::npos)
    done = push();
  require(!done.code, "cannot send your commit to " + server() + ": " + done.error);
}

// A connected worker uses the coordinator it joined, even if login changes mid-run.
string worker_repository(const Client &c) {
  return hosted(c) ? repository(c.host, c.project) : "";
}

void fetch_commit(const string &remote, const string &commit) {
  require(is_commit(commit), "invalid commit");
  if (remote.empty() || remote == "origin") {
    git(".", {"fetch", "-q", "--no-write-fetch-head", "origin", commit});
    return;
  }
  auto done = git_ssh({"fetch", "-q", "--no-tags", "--no-write-fetch-head", remote, commit});
  require(!done.code, "cannot fetch " + commit + ": " + done.error);
}

bool push_work(const string &remote, const fs::path &tree, const string &branch, const string &commit) {
  // Only this job's branch, never forced.
  require(branch.starts_with("orc/orc-") && branch.find(':') == string::npos, "invalid branch");
  const auto refspec = commit + ":refs/heads/" + branch;
  if (remote == "origin")
    return !exec({"git", "-C", tree, "push", "-q", remote, refspec}).code;
  return !git_ssh({"-C", tree, "push", "-q", "--no-follow-tags", remote, refspec}).code;
}

void fetch_branch(const Client &c, const string &branch) {
  const auto from = hosted(c) ? repository(c.host, c.project) : "origin";
  const auto ref = "refs/heads/" + branch;
  auto done = git_ssh({"fetch", "-q", "--no-write-fetch-head", from, ref + ":" + ref});
  if (!done.code)
    return;
  // Our copy may already have everything, for example with your own commits on top.
  auto theirs = git_ssh({"ls-remote", from, ref});
  const bool here = has_ref(ref);
  require(theirs.code || here || !theirs.out.empty(), "this job changed nothing");
  if (!theirs.code && here) {
    const auto commit = theirs.out.substr(0, theirs.out.find('\t'));
    if (commit.empty() || contains(commit, ref))
      return;
  }
  fail("cannot get branch " + branch + ": " + done.error);
}

// The service that runs jobs on this computer.
bool work_here(const string &project, const string &host) {
  Args cmd{"bash", script("service.sh"), toplevel(), project};
  if (!host.empty())
    cmd.push_back(host);
  auto done = exec(cmd);
  if (done.code)
    std::cerr << done.error;
  return !done.code;
}
} // namespace orc
