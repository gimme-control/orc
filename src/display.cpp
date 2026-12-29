// Human output. --json and piped logs never pass through here.
#include "display.hpp"
#include <cctype>
#include <cstdio>
#include <ctime>
#include <sys/ioctl.h>
#include <unistd.h>

namespace orc {
namespace {
struct Range {
  char32_t lo, hi;
};
// Combining marks and other characters that take no column.
const Range zero_width[] = {
    {0x0300, 0x036F}, {0x0483, 0x0489}, {0x0591, 0x05BD}, {0x05BF, 0x05BF}, {0x05C1, 0x05C2},
    {0x05C4, 0x05C5}, {0x05C7, 0x05C7}, {0x0610, 0x061A}, {0x064B, 0x065F}, {0x0670, 0x0670},
    {0x06D6, 0x06DC}, {0x06DF, 0x06E4}, {0x06E7, 0x06E8}, {0x06EA, 0x06ED}, {0x0900, 0x0902},
    {0x093A, 0x093A}, {0x093C, 0x093C}, {0x0941, 0x0948}, {0x094D, 0x094D}, {0x0951, 0x0957},
    {0x0E31, 0x0E31}, {0x0E34, 0x0E3A}, {0x0E47, 0x0E4E}, {0x1AB0, 0x1AFF}, {0x1DC0, 0x1DFF},
    {0x200B, 0x200F}, {0x2060, 0x2064}, {0x20D0, 0x20FF}, {0xFE00, 0xFE0F}, {0xFE20, 0xFE2F},
    {0xFEFF, 0xFEFF}, {0x1F3FB, 0x1F3FF}, {0xE0000, 0xE0FFF},
};
// East Asian wide and emoji presentation characters that take two columns.
const Range wide[] = {
    {0x1100, 0x115F},   {0x231A, 0x231B},   {0x2329, 0x232A},   {0x23E9, 0x23EC},
    {0x23F0, 0x23F0},   {0x23F3, 0x23F3},   {0x25FD, 0x25FE},   {0x2614, 0x2615},
    {0x2648, 0x2653},   {0x267F, 0x267F},   {0x2693, 0x2693},   {0x26A1, 0x26A1},
    {0x26AA, 0x26AB},   {0x26BD, 0x26BE},   {0x26C4, 0x26C5},   {0x26CE, 0x26CE},
    {0x26D4, 0x26D4},   {0x26EA, 0x26EA},   {0x26F2, 0x26F3},   {0x26F5, 0x26F5},
    {0x26FA, 0x26FA},   {0x26FD, 0x26FD},   {0x2705, 0x2705},   {0x270A, 0x270B},
    {0x2728, 0x2728},   {0x274C, 0x274C},   {0x274E, 0x274E},   {0x2753, 0x2755},
    {0x2757, 0x2757},   {0x2795, 0x2797},   {0x27B0, 0x27B0},   {0x27BF, 0x27BF},
    {0x2B1B, 0x2B1C},   {0x2B50, 0x2B50},   {0x2B55, 0x2B55},   {0x2E80, 0x303E},
    {0x3041, 0x33FF},   {0x3400, 0x4DBF},   {0x4E00, 0x9FFF},   {0xA000, 0xA4CF},
    {0xA960, 0xA97F},   {0xAC00, 0xD7A3},   {0xF900, 0xFAFF},   {0xFE10, 0xFE19},
    {0xFE30, 0xFE6F},   {0xFF00, 0xFF60},   {0xFFE0, 0xFFE6},   {0x16FE0, 0x16FE4},
    {0x17000, 0x18AFF}, {0x1B000, 0x1B2FF}, {0x1F004, 0x1F004}, {0x1F0CF, 0x1F0CF},
    {0x1F18E, 0x1F18E}, {0x1F191, 0x1F19A}, {0x1F200, 0x1F251}, {0x1F300, 0x1F64F},
    {0x1F680, 0x1F6FF}, {0x1F7E0, 0x1F7EB}, {0x1F90C, 0x1F9FF}, {0x1FA70, 0x1FAFF},
    {0x20000, 0x2FFFD}, {0x30000, 0x3FFFD},
};
template <size_t N> bool within(const Range (&table)[N], char32_t c) {
  for (const auto &r : table)
    if (c >= r.lo && c <= r.hi)
      return true;
  return false;
}
bool bidi_control(char32_t c) { return (c >= 0x202A && c <= 0x202E) || (c >= 0x2066 && c <= 0x2069); }

// Skip a CSI body that starts at i. Stops without swallowing anything unusual.
size_t skip_csi(std::string_view s, size_t i) {
  for (size_t j = i; j < s.size(); ++j) {
    auto b = static_cast<unsigned char>(s[j]);
    if (b >= 0x40 && b <= 0x7E)
      return j + 1; // final byte
    if (b < 0x20 || b > 0x7E)
      return j; // not part of a CSI: keep it
  }
  return s.size();
}
// Skip an OSC, DCS or similar string. An unterminated one only loses its introducer.
size_t skip_string(std::string_view s, size_t i) {
  for (size_t j = i; j < s.size(); ++j) {
    auto b = static_cast<unsigned char>(s[j]);
    if (b == 0x07)
      return j + 1;
    if (b == 0x1B)
      return j + 1 < s.size() && s[j + 1] == '\\' ? j + 2 : j;
    if (b == 0xC2 && j + 1 < s.size() && static_cast<unsigned char>(s[j + 1]) == 0x9C)
      return j + 2;
  }
  return i;
}
size_t skip_escape(std::string_view s, size_t i) {
  // s[i] is ESC.
  size_t j = i + 1;
  if (j >= s.size())
    return j;
  auto c = static_cast<unsigned char>(s[j]);
  if (c == '[')
    return skip_csi(s, j + 1);
  if (c == ']' || c == 'P' || c == 'X' || c == '^' || c == '_')
    return skip_string(s, j + 1);
  if (c < 0x20)
    return j; // ESC followed by a control: drop the ESC only
  while (c >= 0x20 && c <= 0x2F && j + 1 < s.size())
    c = static_cast<unsigned char>(s[++j]);
  return j + 1;
}

size_t cut_at(std::string_view s, int width) {
  int w = 0;
  size_t i = 0;
  while (i < s.size()) {
    size_t start = i;
    int cw = codepoint_width(next_codepoint(s, i));
    if (w + cw > width)
      return start ? start : i;
    w += cw;
  }
  return s.size();
}

const string &get(const Row &r, const char *key) {
  static const string none;
  auto it = r.find(key);
  return it == r.end() ? none : it->second;
}
long to_long(const string &s, long fallback = -1) {
  long n = 0;
  auto [p, ec] = std::from_chars(s.data(), s.data() + s.size(), n);
  return ec == std::errc{} && p == s.data() + s.size() && !s.empty() ? n : fallback;
}
std::vector<string> split(const string &s, char sep) {
  std::vector<string> out;
  size_t i = 0;
  while (i <= s.size()) {
    size_t e = s.find(sep, i);
    if (e == string::npos)
      e = s.size();
    if (e > i)
      out.push_back(s.substr(i, e - i));
    i = e + 1;
  }
  return out;
}
string join(const std::vector<string> &items, const string &sep) {
  string out;
  for (const auto &s : items)
    out += (out.empty() ? "" : sep) + s;
  return out;
}
string plural(long n, const string &word) { return to_string(n) + " " + word + (n == 1 ? "" : "s"); }
string bytes_text(long b) {
  const char *units[] = {"B", "KiB", "MiB", "GiB", "TiB"};
  double v = double(b);
  int u = 0;
  while (v >= 1024 && u < 4) {
    v /= 1024;
    ++u;
  }
  char buf[32];
  std::snprintf(buf, sizeof buf, u ? "%.1f %s" : "%.0f %s", v, units[u]);
  return buf;
}
string ago_seconds(long d) {
  if (d < 5)
    return "just now";
  if (d < 60)
    return to_string(d) + "s ago";
  if (d < 3600)
    return to_string(d / 60) + "m ago";
  if (d < 86400)
    return to_string(d / 3600) + "h ago";
  return to_string(d / 86400) + "d ago";
}
string capitalize(string s) {
  if (!s.empty() && s[0] >= 'a' && s[0] <= 'z')
    s[0] = char(s[0] - 'a' + 'A');
  if (!s.empty() && s.back() != '.' && s.back() != '?' && s.back() != '!')
    s += '.';
  return s;
}
string status_sgr(const string &s) {
  if (s == "running")
    return "36";
  if (s == "blocked")
    return "1;33";
  if (s == "review")
    return "35";
  if (s == "completed")
    return "32";
  if (s == "failed" || s == "lost" || s == "launcher failed")
    return "31";
  if (s == "stopped" || s == "stopping")
    return "2";
  return "";
}
string state_sgr(const string &s) {
  if (s == "available")
    return "32";
  if (s == "full")
    return "33";
  if (s == "stale")
    return "2";
  if (s == "provider backoff")
    return "31";
  return "";
}
string machine_of(const Row &r) {
  if (!get(r, "worker").empty())
    return get(r, "worker");
  for (const auto &tag : split(get(r, "tags"), ','))
    if (tag.size() > 1 && tag[0] == '@')
      return tag.substr(1);
  return "any";
}
string requirements(const Row &r) {
  std::vector<string> out;
  for (const auto &tag : split(get(r, "tags"), ','))
    if (tag[0] != '@')
      out.push_back(tag);
  return join(out, ", ");
}
// Commit hashes in operational results become ten characters unless --verbose.
string short_hashes(const string &s, const Style &st) {
  if (st.verbose)
    return s;
  string out;
  size_t i = 0;
  while (i < s.size()) {
    size_t j = i;
    while (j < s.size() && ((s[j] >= '0' && s[j] <= '9') || (s[j] >= 'a' && s[j] <= 'f')))
      ++j;
    if (j == i)
      out += s[i++];
    else {
      out.append(s, i, j - i >= 40 ? 10 : j - i);
      i = j;
    }
  }
  return out;
}
// First line of a prompt without Markdown heading marks.
string headline(const string &prompt) {
  string line = first_line(prompt);
  size_t i = line.find_first_not_of("# ");
  return i == string::npos ? "" : line.substr(i);
}
int nonblank_lines(const string &text) {
  int n = 0;
  for (const auto &l : split(clean(text, true), '\n'))
    if (l.find_first_not_of(' ') != string::npos)
      ++n;
  return n;
}

// Tables: aligned columns, one flexible column takes what the terminal has left.
struct Cell {
  string text, sgr;
};
struct Col {
  string head;
  bool right = false;
  int drop = 0; // dropped on narrow terminals, highest first
  bool flex = false;
  int cap = 32;
};
struct TRow {
  string heading;
  std::vector<Cell> cells;
};
void table(std::ostream &out, const Style &st, const std::vector<Col> &cols,
           const std::vector<TRow> &rows, bool header = true, int indent = 0) {
  const size_t n = cols.size();
  std::vector<int> w(n, 0);
  std::vector<bool> on(n, true);
  int flex = -1;
  for (size_t i = 0; i < n; ++i) {
    int head = header ? text_width(cols[i].head) : 0;
    w[i] = head;
    for (const auto &r : rows)
      if (r.heading.empty() && i < r.cells.size())
        w[i] = std::max(w[i], text_width(r.cells[i].text));
    if (cols[i].flex)
      flex = int(i);
    else
      w[i] = std::min(w[i], std::max(cols[i].cap, head));
  }
  auto used = [&] {
    int total = indent, count = 0;
    for (size_t i = 0; i < n; ++i)
      if (on[i]) {
        ++count;
        if (int(i) != flex)
          total += w[i];
      }
    return total + 2 * std::max(0, count - 1);
  };
  for (;;) {
    int room = st.width - used();
    if (flex >= 0 ? room >= std::min(w[flex], 24) : room >= 0)
      break;
    int victim = -1;
    for (size_t i = 0; i < n; ++i)
      if (on[i] && cols[i].drop > 0 && (victim < 0 || cols[i].drop > cols[victim].drop))
        victim = int(i);
    if (victim < 0)
      break;
    on[victim] = false;
  }
  if (flex >= 0)
    w[flex] = std::max(std::min(w[flex], st.width - used()),
                       std::max(8, header ? text_width(cols[flex].head) : 0));
  int last = -1;
  for (size_t i = 0; i < n; ++i)
    if (on[i])
      last = int(i);
  auto line = [&](const std::vector<Cell> *cells) {
    string s(indent, ' ');
    bool first = true;
    for (size_t i = 0; i < n; ++i) {
      if (!on[i])
        continue;
      if (!first)
        s += "  ";
      first = false;
      string text = cells ? (i < cells->size() ? (*cells)[i].text : "") : cols[i].head;
      string sgr = cells ? (i < cells->size() ? (*cells)[i].sgr : "") : "1";
      text = fit(text, w[i], st.unicode);
      string gap(std::max(0, w[i] - text_width(text)), ' ');
      if (cols[i].right)
        s += gap + paint(st, sgr, text);
      else
        s += paint(st, sgr, text) + (int(i) == last ? "" : gap);
    }
    while (!s.empty() && s.back() == ' ')
      s.pop_back();
    out << s << '\n';
  };
  if (header)
    line(nullptr);
  bool first = true;
  for (const auto &r : rows) {
    if (!r.heading.empty()) {
      // Headings stay at the margin, with a blank line between sections.
      out << (first ? "" : "\n") << paint(st, "1", r.heading) << '\n';
    } else
      line(&r.cells);
    first = false;
  }
}

// Light Markdown: headings, lists and code blocks, wrapped to the width.
std::vector<string> format_text(const string &raw, int width, const Style &st) {
  std::vector<string> out;
  width = std::max(width, 20);
  const string text = clean(raw, true);
  bool code = false, blank = true;
  size_t pos = 0;
  while (pos <= text.size()) {
    size_t nl = text.find('\n', pos);
    if (nl == string::npos)
      nl = text.size();
    string line = text.substr(pos, nl - pos);
    pos = nl + 1;
    while (!line.empty() && line.back() == ' ')
      line.pop_back();
    const size_t lead = line.find_first_not_of(' ');
    const string body = lead == string::npos ? "" : line.substr(lead);
    if (body.starts_with("```")) {
      code = !code;
      continue;
    }
    if (code) {
      std::string_view rest = line;
      do {
        size_t n = cut_at(rest, width - 2);
        out.push_back("  " + string(rest.substr(0, n)));
        rest.remove_prefix(n);
      } while (!rest.empty());
      blank = false;
      continue;
    }
    if (body.empty()) {
      if (!blank)
        out.push_back("");
      blank = true;
      continue;
    }
    blank = false;
    if (body[0] == '#') {
      size_t h = body.find_first_not_of('#');
      if (h != string::npos && h <= 6 && body[h] == ' ') {
        for (const auto &l : wrap(body.substr(h + 1), width))
          out.push_back(paint(st, "1", l));
        continue;
      }
    }
    size_t marker = 0;
    if ((body[0] == '-' || body[0] == '*' || body[0] == '+') && body.size() > 1 && body[1] == ' ')
      marker = 2;
    else {
      size_t d = 0;
      while (d < body.size() && std::isdigit(static_cast<unsigned char>(body[d])))
        ++d;
      if (d > 0 && d < 4 && d + 1 < body.size() && (body[d] == '.' || body[d] == ')') &&
          body[d + 1] == ' ')
        marker = d + 2;
    }
    if (marker) {
      string bullet = marker == 2 ? (st.unicode ? "• " : "- ") : body.substr(0, marker);
      string first(std::min<size_t>(lead, size_t(width / 2)), ' ');
      string indent(first.size() + size_t(text_width(bullet)), ' ');
      auto lines = wrap(body.substr(marker), std::max(8, width - int(indent.size())));
      for (size_t i = 0; i < lines.size(); ++i)
        out.push_back((i ? indent : first + bullet) + lines[i]);
      continue;
    }
    if (body[0] == '|') {
      out.push_back(line); // tables keep their layout
      continue;
    }
    for (const auto &l : wrap(line, width))
      out.push_back(l);
  }
  while (!out.empty() && out.back().empty())
    out.pop_back();
  return out;
}

const std::vector<Col> job_columns{{"ID", true, 0, false, 8},      {"STATUS", false, 0, false, 10},
                                   {"AGENT", false, 2, false, 12}, {"MACHINE", false, 3, false, 16},
                                   {"AGE", false, 1, false, 10},   {"TITLE", false, 0, true, 0}};
TRow job_line(const Row &r, const string &title) {
  TRow t;
  t.cells = {{clean(get(r, "id"), false), ""},
             {clean(get(r, "status"), false), status_sgr(get(r, "status"))},
             {clean(get(r, "agent"), false), ""},
             {clean(machine_of(r), false), ""},
             {ago(get(r, "created"), now_seconds()), "2"},
             {title, ""}};
  return t;
}

void render_list(std::ostream &out, const Style &st, const View &v, const Rows &rows) {
  if (rows.empty()) {
    out << "No jobs yet in " << clean(v.project, false) << ".\n";
    if (st.tty)
      out << paint(st, "2", "Start one: orc run \"describe the task\"") << '\n';
    return;
  }
  std::vector<TRow> lines;
  for (const auto &r : rows)
    lines.push_back(job_line(r, title_of(get(r, "prompt"), st.unicode)));
  table(out, st, job_columns, lines);
  if (st.tty) {
    if (v.more)
      out << paint(st, "2", "Showing the newest " + to_string(rows.size()) + ". More: orc log --limit 100")
          << '\n';
    out << paint(st, "2", "Details: orc show ID") << '\n';
  }
}

std::vector<std::pair<string, string>> next_steps(const Row &t) {
  const string id = get(t, "id"), status = get(t, "status");
  const bool live = get(t, "run_status") == "running", chat = get(t, "policy") == "chat";
  std::vector<std::pair<string, string>> s;
  if (status == "queued") {
    s.push_back({"orc workers", "check that a machine can take it"});
    s.push_back({"orc stop " + id, "cancel it"});
  } else if (status == "blocked" && live) {
    s.push_back({"orc reply " + id + " \"answer\"", "answer and let it continue"});
    s.push_back({"orc stop " + id, "stop it instead"});
  } else if (status == "running") {
    s.push_back({"orc watch " + id, "watch it live"});
    s.push_back({"orc attach " + id, get(t, "interactive") == "1" ? "join its terminal" : "stop it and take over the conversation"});
    s.push_back({"orc stop " + id, chat ? "end its agent and save its files" : "stop it"});
  } else if (status == "stopping")
    s.push_back({"orc show " + id, "check again in a few seconds"});
  else {
    if (status == "review" || (chat && !get(t, "branch").empty())) {
      s.push_back({"orc diff " + id, "read its changes"});
      s.push_back({"orc merge " + id, "merge them into your branch"});
    }
    if (!chat && !get(t, "run").empty())
      s.push_back({"orc watch " + id, "read what it did"});
    if (chat || !get(t, "run").empty())
      s.push_back({"orc attach " + id, "go on with the conversation"});
    if (!chat) {
      s.push_back({"orc reply " + id + " \"text\"", "ask for more, in a new job"});
      s.push_back({"orc retry " + id, "run it again"});
    }
    if (status != "completed" && status != "stopped")
      s.push_back({"orc close " + id, status == "review" ? "finish without merging" : "put it away"});
  }
  return s;
}

void section(std::ostream &out, const Style &st, const string &heading) { out << '\n' << paint(st, "1", heading) << '\n'; }

void render_messages(std::ostream &out, const Style &st, const Rows &rows, bool agent, int width) {
  const long now = now_seconds();
  bool first = true;
  for (const auto &r : rows) {
    const string &sender = get(r, "sender");
    string who = agent ? "human" : "you";
    if (sender.starts_with("run-"))
      who = "agent";
    out << (first ? "" : "\n") << "  " << who << paint(st, "2", "  " + ago(get(r, "created"), now)) << '\n';
    for (const auto &l : format_text(get(r, "body"), width - 4, st))
      out << (l.empty() ? "" : "    " + l) << '\n';
    first = false;
  }
}

void render_runs(std::ostream &out, const Style &st, const Rows &rows) {
  const long now = now_seconds();
  std::vector<Col> cols{{"RUN", true, 0, false, 8},      {"STATUS", false, 0, false, 10},
                        {"MACHINE", false, 3, false, 20}, {"STARTED", false, 2, false, 12},
                        {"TOOK", false, 1, false, 12},    {"RESULT", false, 0, true, 0}};
  std::vector<TRow> lines;
  for (const auto &r : rows) {
    const long started = to_long(get(r, "started")), finished = to_long(get(r, "finished"));
    string took;
    if (started > 0 && finished > 0)
      took = span(finished - started);
    else if (started > 0 && get(r, "status") == "running")
      took = span(now - started) + " so far";
    TRow t;
    t.cells = {{clean(get(r, "id"), false), ""},
               {clean(get(r, "status"), false), status_sgr(get(r, "status"))},
               {clean(get(r, "worker"), false), ""},
               {ago(get(r, "started"), now), "2"},
               {took, ""},
               {short_hashes(first_line(get(r, "detail")), st), ""}};
    lines.push_back(std::move(t));
  }
  table(out, st, cols, lines, true, 2);
}

void render_events(std::ostream &out, const Style &st, const Rows &rows) {
  const long now = now_seconds();
  std::vector<TRow> lines;
  for (const auto &r : rows) {
    TRow t;
    t.cells = {{ago(get(r, "created"), now), "2"}, {clean(get(r, "kind"), false), status_sgr(get(r, "kind"))}};
    lines.push_back(std::move(t));
  }
  table(out, st, {{"WHEN", false, 0, false, 14}, {"EVENT", false, 0, true, 0}}, lines, false, 2);
}

void render_show(std::ostream &out, const Style &st, const View &v, const Rows &rows) {
  if (rows.empty())
    return;
  const Row &t = rows.front();
  const long now = now_seconds();
  const string id = clean(get(t, "id"), false), status = get(t, "status");
  const int width = std::min(st.width, 100);
  auto part = [&](const char *key) { return get(t, key).empty() ? Rows{} : parse_rows(get(t, key)); };
  auto thread = part("thread");
  const auto runs = part("runs"), events = part("events");
  Row run;
  for (const auto &r : runs)
    if (get(r, "id") == get(t, "run"))
      run = r;
  string head = headline(get(t, "prompt"));
  if (head.empty())
    head = "Chat";
  const string label = "#" + id + "  ";
  auto lines = wrap(head, std::max(20, width - int(label.size())));
  for (size_t i = 0; i < lines.size() && i < 3; ++i) {
    string l = lines[i];
    if (i == 2 && lines.size() > 3)
      l += st.unicode ? " …" : " ...";
    out << (i == 0 ? paint(st, "1", label) : string(label.size(), ' ')) << paint(st, "1", l) << '\n';
  }
  auto field = [&](const char *name, const string &value, const string &sgr) {
    if (value.empty())
      return;
    out << "  " << paint(st, "2", pad(name, 9)) << paint(st, sgr, fit(value, std::max(10, st.width - 11), st.unicode))
        << '\n';
  };
  const bool live = get(t, "run_status") == "running";
  string state = clean(status, false);
  if (status == "blocked")
    state += live ? ", waiting for your answer" : ", but its run has ended";
  else if (status == "review")
    state += ", waiting for your review";
  else if (status == "idle")
    state += ", a chat you can open again";
  else if (status == "running" && get(t, "turn") == "yours")
    state += ", your turn";
  field("Status", state, status_sgr(status));
  if (!get(t, "parent").empty())
    field("Follows", "job " + clean(get(t, "parent"), false), "");
  field("Agent", clean(get(t, "agent"), false), "");
  field("Model", clean(get(t, "model"), false), "");
  string machine = clean(machine_of(t), false);
  if (get(t, "worker").empty())
    machine = machine == "any" ? "first free worker" : "waiting for " + machine;
  field("Machine", machine, "");
  const long started = to_long(get(run, "started")), finished = to_long(get(run, "finished"));
  string when;
  if (status == "queued" || get(t, "run").empty())
    when = "queued " + ago(get(t, "created"), now);
  else if (started > 0 && finished > 0)
    when = "ran " + span(finished - started) + ", finished " + ago(get(run, "finished"), now);
  else if (started > 0)
    when = "running for " + span(now - started);
  else
    when = "created " + ago(get(t, "created"), now);
  field("Time", when, "");
  field("Branch", clean(get(t, "branch"), false), "");
  field("Requires", clean(requirements(t), false), "");
  const string result = first_line(get(t, "detail"));
  if (result != first_line(get(t, "memo")))
    field("Result", short_hashes(result, st), "");
  if (!get(t, "memo").empty()) {
    section(out, st, status == "blocked" ? "Question" : "Report");
    for (const auto &l : format_text(get(t, "memo"), width - 2, st))
      out << (l.empty() ? "" : "  " + l) << '\n';
  } else if ((status == "queued" || status == "running") && get(t, "policy") != "chat")
    out << '\n' << paint(st, "2", "No report yet.") << '\n';
  // The report is also a message. Say it once.
  if (auto same = std::find_if(thread.rbegin(), thread.rend(), [&](const Row &r) { return get(r, "body") == get(t, "memo"); });
      same != thread.rend())
    thread.erase(std::next(same).base());
  if (!thread.empty()) {
    section(out, st, "Messages");
    render_messages(out, st, thread, v.agent, width);
  }
  if (runs.size() > 1 || (st.verbose && !runs.empty())) {
    section(out, st, "Runs");
    render_runs(out, st, runs);
  }
  const bool long_prompt = nonblank_lines(get(t, "prompt")) > 1 || lines.size() > 3;
  if (v.prompt) {
    section(out, st, "Prompt");
    for (const auto &l : wrap(clean(get(t, "prompt"), true), width - 2))
      out << (l.empty() ? "" : "  " + l) << '\n';
  }
  if (!v.agent) {
    auto steps = next_steps(t);
    if (!v.prompt && long_prompt)
      steps.push_back({"orc show " + id + " --prompt", "read the whole prompt"});
    section(out, st, "Next");
    int cw = 0;
    for (const auto &s : steps)
      cw = std::max(cw, text_width(s.first));
    cw = std::min(cw, 40);
    for (const auto &[cmd, why] : steps) {
      if (st.width - cw - 4 >= 16)
        out << "  " << pad(cmd, cw) << "  " << paint(st, "2", fit(why, st.width - cw - 4, st.unicode)) << '\n';
      else
        out << "  " << cmd << "\n    " << paint(st, "2", why) << '\n';
    }
  }
  if (st.verbose) {
    if (!events.empty()) {
      section(out, st, "Events");
      render_events(out, st, events);
    }
    section(out, st, "Details");
    for (const auto &[k, val] : t)
      if (!val.empty() && k != "prompt" && k != "memo" && k != "thread" && k != "runs" && k != "events")
        out << "  " << pad(clean(k, false), 16) << fit(clean(val, false), std::max(10, st.width - 18), st.unicode) << '\n';
    for (const auto &[k, val] : run)
      if (!val.empty() && k != "detail")
        out << "  " << pad("run." + clean(k, false), 16) << fit(clean(val, false), std::max(10, st.width - 18), st.unicode)
            << '\n';
  }
}

void workers_table(std::ostream &out, const Style &st, const Rows &rows, bool header, int indent) {
  std::vector<Col> cols{{"NAME", false, 0, false, 24}, {"STATE", false, 0, false, 34},
                        {"FREE", true, 0, false, 7},   {"AGENTS", false, 2, false, 24},
                        {"TAGS", false, 3, false, 20}, {"SEEN", false, 1, false, 12}};
  if (st.verbose)
    cols.push_back({"HOST", false, 4, false, 24});
  std::vector<TRow> lines;
  for (const auto &w : rows) {
    string state = get(w, "state");
    if (!get(w, "deferred_agents").empty() && state != "provider backoff")
      state += " (" + get(w, "deferred_agents") + " backing off)";
    const long age = to_long(get(w, "age"));
    TRow t;
    t.cells = {{clean(get(w, "name"), false), ""},
               {clean(state, false), state_sgr(get(w, "state"))},
               {clean(get(w, "free") + "/" + get(w, "slots"), false), ""},
               {clean(get(w, "agent"), false), ""},
               {clean(get(w, "tags"), false), "2"},
               {age >= 0 ? ago_seconds(age) : "", "2"}};
    if (st.verbose)
      t.cells.push_back({clean(get(w, "host"), false), ""});
    lines.push_back(std::move(t));
  }
  table(out, st, cols, lines, header, indent);
}

void render_workers(std::ostream &out, const Style &st, const View &v, const Rows &rows) {
  if (rows.empty()) {
    out << "No machine has joined " << clean(v.project, false) << " yet.\n";
    if (st.tty)
      out << paint(st, "2", "How to start one: orc help worker") << '\n';
    return;
  }
  workers_table(out, st, rows, true, 0);
}

void render_status(std::ostream &out, const Style &st, const View &v, const Rows &rows) {
  if (rows.empty())
    return;
  const Row &info = rows.front();
  const Rows workers(rows.begin() + 1, rows.end());
  const bool doctor = v.op == "doctor";
  const string dot = st.unicode ? " · " : " - ";
  auto count = [&](const string &s) { return to_long(get(info, ("tasks_" + s).c_str()), 0); };

  Rows recent, inbox;
  if (v.client && !doctor) {
    try {
      if (count("running") || count("stopping") || count("queued"))
        recent = v.client->jobs(48);
      if (count("blocked") || count("review"))
        inbox = v.client->ask("inbox");
    } catch (const std::exception &) {
      // The counts below still come from the status row.
    }
  }

  struct Note {
    string text, fix;
    bool bad;
  };
  std::vector<Note> notes;
  long free_slots = 0;
  bool on_demand = get(info, "routing").find("on demand") != string::npos;
  int stale = 0;
  std::vector<string> stale_names;
  for (const auto &w : workers) {
    free_slots += to_long(get(w, "free"), 0);
    if (get(w, "state") == "on-demand")
      on_demand = true;
    else if (get(w, "liveness") == "stale" && ++stale <= 3)
      stale_names.push_back(clean(get(w, "name"), false));
  }
  const long queued = count("queued");
  if (queued > 0 && free_slots == 0 && !on_demand)
    notes.push_back({plural(queued, "job") + " waiting, but no machine has a free slot", "orc workers", true});
  if (workers.empty() && !on_demand)
    notes.push_back({"No machine has joined this project yet", "orc help worker", false});
  if (stale)
    notes.push_back({"Not heard from " + join(stale_names, ", ") +
                         (stale > 3 ? " and " + to_string(stale - 3) + " more" : "") + " for over a minute",
                     "check the worker service on that machine", false});
  if (get(info, "build_match") == "no") {
    const string there = clean(get(info, "version"), false);
    notes.push_back({there == ORC_VERSION ? "The server runs a different build of orc " + there
                                         : "The server runs orc " + there + ", this is orc " ORC_VERSION,
                     "orc login " + clean(v.coordinator, false), false});
  }
  const long disk = to_long(get(info, "disk_free_bytes"), -1);
  if (doctor) {
    if (get(info, "integrity") != "ok")
      notes.push_back({"Database check failed: " + clean(get(info, "integrity"), false),
                       "restore a backup, see README section Deployment and recovery", true});
    if (!get(info, "journal").empty() && get(info, "journal") != "wal")
      notes.push_back({"The database is not in WAL mode", "check ORC_HOME is on local Linux storage", false});
    if (get(info, "backup") == "never" || get(info, "backup") == "STALE")
      notes.push_back({get(info, "backup") == "never" ? "This database has never been backed up"
                                                      : "The last backup is " + ago(get(info, "last_backup"), now_seconds()),
                       "run orc init again", true});
    if (disk >= 0 && disk < (1L << 30))
      notes.push_back({"Only " + bytes_text(disk) + " free on the server's disk",
                       "free space or archive old runs (scripts/maintenance.py gc)", true});
  }
  bool bad = false;
  for (const auto &n : notes)
    bad = bad || n.bad;
  const string where = v.coordinator == "local" ? "this computer" : clean(v.coordinator, false);
  out << paint(st, "1", clean(v.project, false)) << dot << where << dot
      << (bad ? paint(st, "1;33", "needs attention") : paint(st, "32", "healthy")) << '\n';
  for (const auto &n : notes) {
    out << "  " << (n.bad ? paint(st, "33", "!") : paint(st, "2", "-")) << ' ' << n.text << '\n';
    if (!n.fix.empty())
      out << "    " << paint(st, "2", "try: " + n.fix) << '\n';
  }

  if (doctor) {
    const std::vector<std::pair<string, string>> checks{
        {"Database", get(info, "integrity") == "ok" ? "ok" : clean(get(info, "integrity"), false)},
        {"Journal", clean(get(info, "journal"), false)},
        {"Backup", get(info, "backup") == "ok" ? ago(get(info, "last_backup"), now_seconds()) : clean(get(info, "backup"), false)},
        {"Disk free", disk >= 0 ? bytes_text(disk) : ""},
        {"Schema", "version " + clean(get(info, "schema"), false)},
        {"Build", get(info, "build_match") == "yes" ? "same as this orc" : "differs from this orc"},
        {"Routing", clean(get(info, "routing"), false)},
    };
    out << '\n' << paint(st, "1", "Checks") << '\n';
    for (const auto &[k, val] : checks)
      if (!val.empty())
        out << "  " << paint(st, "2", pad(k, 10)) << val << '\n';
  } else {
    std::vector<TRow> lines;
    const long most = std::max(5, st.height / 3);
    auto add = [&](const string &heading, long total, const Rows &from, auto pick) {
      if (total <= 0)
        return;
      lines.push_back({heading + " (" + to_string(total) + ")", {}});
      long listed = 0;
      for (const auto &r : from) {
        if (!pick(r))
          continue;
        if (listed == most)
          break;
        ++listed;
        // What it asks or reports says more than what it was told.
        const string &memo = get(r, "memo");
        const bool said = !memo.empty() && memo != get(r, "detail");
        lines.push_back(job_line(r, said ? first_line(memo) : title_of(get(r, "prompt"), st.unicode)));
      }
      if (total > listed) {
        TRow t;
        t.cells = {{"", ""}, {"", ""}, {"", ""}, {"", ""}, {"", ""},
                   {"+" + to_string(total - listed) + " more: orc log", "2"}};
        lines.push_back(std::move(t));
      }
    };
    add("Needs you", count("blocked") + count("review"), inbox,
        [](const Row &) { return true; });
    add("Running", count("running") + count("stopping"), recent,
        [](const Row &r) { return get(r, "status") == "running" || get(r, "status") == "stopping"; });
    add("Waiting", queued, recent, [](const Row &r) { return get(r, "status") == "queued"; });
    out << '\n';
    if (lines.empty())
      out << "Nothing is running, waiting or needs you.\n";
    else
      table(out, st, job_columns, lines, false, 2);
  }
  if (!workers.empty()) {
    out << '\n' << paint(st, "1", "Machines") << '\n';
    workers_table(out, st, workers, false, 2);
  }
  if (!doctor) {
    std::vector<string> done;
    for (const string s : {"idle", "completed", "failed", "stopped", "lost"})
      if (count(s) > 0)
        done.push_back(to_string(count(s)) + " " + s);
    if (!done.empty())
      out << '\n' << paint(st, "2", "Not running: " + join(done, ", ")) << '\n';
  }
  if (st.verbose) {
    out << '\n' << paint(st, "1", "Details") << '\n';
    for (const auto &[k, val] : info)
      if (!val.empty())
        out << "  " << pad(clean(k, false), 16) << clean(val, false) << '\n';
  }
  if (v.home) {
    out << '\n' << paint(st, "1", "Common commands") << '\n';
    const std::pair<const char *, const char *> common[] = {
        {"orc run \"PROMPT\"", "start a job"}, {"orc chat", "talk to an agent"},
        {"orc log", "all jobs"},              {"orc show ID", "read one job"},
        {"orc diff ID", "what it changed"},   {"orc merge ID", "take its changes"}};
    for (const auto &[cmd, why] : common)
      out << "  " << pad(cmd, 22) << paint(st, "2", why) << '\n';
  }
}

void render_ack(std::ostream &out, const Style &st, const View &v, const Rows &rows) {
  const string &op = v.op;
  const string id = clean(get(v.request, "id"), false);
  const Row first = rows.empty() ? Row{} : rows.front();
  auto warn = [&] {
    if (!get(first, "warning").empty())
      out << "  " << paint(st, "33", "Saved, but no worker started yet. It runs when a worker next polls.") << '\n';
  };
  if (op == "assign") {
    const string n = clean(get(first, "id"), false);
    if (get(first, "replayed") == "1")
      out << "Job " << n << " was already submitted with this request ID. It is "
          << clean(get(first, "status"), false) << ".\n";
    else
      out << "Queued job " << n << ": "
          << fit(title_of(get(v.request, "prompt"), st.unicode), std::max(20, st.width - 20), st.unicode) << '\n';
    if (!v.note.empty())
      out << "  " << paint(st, "33", v.note) << '\n';
    warn();
    if (st.tty)
      out << paint(st, "2", "Follow it: orc watch " + n) << '\n';
  } else if (op == "retry") {
    out << "Job " << id << " is queued again.\n";
    warn();
  } else if (op == "stop")
    out << (get(first, "status") == "stopped" ? "Stopped job " + id + " before it started.\n"
                                              : "Stopping job " + id + ". It ends within a few seconds.\n");
  else if (op == "send")
    out << "Note saved in job " << id << "'s thread. "
        << (v.note.empty() ? "It is not waiting for an answer, so the agent is not told." : clean(v.note, false)) << '\n';
  else if (op == "resume")
    out << "Job " << id << " continues with your answer.\n";
  else if (op == "resolve") {
    out << "Closed job " << id << ".\n";
    if (!v.note.empty())
      out << clean(v.note, false) << ".\n";
  }
  else if (op == "block")
    out << (v.agent ? "The human answered:\n" + clean(get(first, "answer"), true) + "\n"
                    : "Paused job " + id + ". Continue it with: orc reply " + id + " \"answer\"\n");
  else if (op == "memo")
    out << "Memo saved" << (id.empty() ? "" : " on job " + id) << ".\n";
  else if (op == "reply")
    out << "Posted to " << (id.empty() ? "this job" : "job " + id) << "'s thread.\n";
  else if (op == "init") {
    const bool here = v.coordinator == "local";
    out << "Project " << clean(v.project, false) << " is ready. Its jobs run on "
        << (here ? "this computer" : clean(v.coordinator, false)) << (!here && v.service == 1 ? " and on this computer" : "")
        << ".\n";
    if (v.service == 2)
      out << "Nothing runs jobs on this computer yet. Start a worker yourself, for example:\n"
          << "  orc worker -- PROGRAM '{prompt}'\n";
    if (st.tty)
      out << paint(st, "2", "Next: orc run \"describe the task\"") << '\n';
  }
}

struct Hint {
  string sentence, fix, label = "try";
};
string usage_of(const string &op) {
  auto *c = find_command(op);
  return c ? c->usage : "orc help";
}
Hint explain(const string &m, const ErrorContext &e) {
  auto has = [&](const char *s) { return m.find(s) != string::npos; };
  const string id = e.id.empty() ? "ID" : clean(e.id, false);
  const string project = clean(e.project, false);
  const string op = clean(e.op, false);
  if (m.starts_with("unknown command: ")) {
    const string typo = m.substr(17);
    const string near = closest_command(typo);
    if (near.empty())
      return {"'" + clean(typo, false) + "' is not an orc command.", "orc help", "see"};
    return {"'" + clean(typo, false) + "' is not an orc command.", "orc " + near, "did you mean"};
  }
  if (has("this folder is not an Orc project"))
    return {"This folder is not an Orc project yet.", "orc init"};
  if (has("unknown project"))
    return {"The server does not know project " + project + ".", "orc init"};
  if (has("assignment not found"))
    return {"Job " + id + " not found in project " + project + ".", "orc log"};
  if (has("run not found")) {
    if (!e.run.empty())
      return {"Job " + id + " has no run " + clean(e.run, false) + ".", "orc show " + id};
    return {"Job " + id + " has not started yet, so it has no output.", "orc watch " + id};
  }
  if (m == "job has no branch")
    return {"Job " + id + " has not started, so it has no changes yet.", "orc show " + id};
  if (has("commit or stash your own changes first"))
    return {"You have uncommitted changes here. Nothing was merged.", "git stash   (or commit them, then merge again)"};
  if (has("merge stopped, nothing changed"))
    return {capitalize(clean(m, false)), "git merge BRANCH   (to resolve it by hand, see orc show " + id + " for the branch)"};
  if (has("not in review"))
    return {"Job " + id + " is not in review, so there is nothing to merge or close.", "orc show " + id};
  if (has("assignment is not blocked"))
    return {"Job " + id + " is not waiting for an answer.", "orc show " + id};
  if (has("run ended, send guidance and retry"))
    return {"Job " + id + " is blocked, but its run has ended, so it cannot continue.",
            "orc retry " + id};
  if (has("assignment is not active"))
    return {"Job " + id + " is not queued or running, so there is nothing to stop.", "orc show " + id};
  if (has("already active"))
    return {"Job " + id + " is still active.", "orc stop " + id + ", then retry once it has stopped"};
  if (m == "not logged in")
    return {"This computer is not logged in to a server.", "orc login USER@SERVER"};
  if (m == "not a Git repository")
    return {"This folder is not a Git repository.", "git init"};
  if (m == "no commit yet")
    return {"This repository has no commit yet, and jobs start from one.", "git add . && git commit -m \"First commit\""};
  if (has("name taken: "))
    return {"Another repository already uses the name " + clean(m.substr(m.find(": ") + 2), false) + ".",
            "orc init OTHER-NAME"};
  if (m == "never ran")
    return {"Job " + id + " never ran, so there is no conversation to open.", "orc retry " + id};
  if (m == "a chat is not retried")
    return {"Chat " + id + " goes on where it was when you open it.", "orc attach " + id};
  if (m == "a chat has no log")
    return {"Chat " + id + " is not running, so there is nothing to watch.", "orc attach " + id};
  if (m == "still running")
    return {"Chat " + id + " is still running, so its latest work is not saved yet.", "orc stop " + id + ", then merge again"};
  if (m == "already closed")
    return {"Chat " + id + " is already closed.", "orc attach " + id + "   (opens it again)"};
  if (m == "not running")
    return {"Job " + id + " is not running, so it cannot be paused.", "orc show " + id};
  if (has("resume or stop before replacing"))
    return {"Job " + id + " is waiting for an answer, so its memo cannot be replaced.", "orc reply " + id + " \"answer\""};
  if (has("empty assignment"))
    return {"The prompt is empty.", "orc run \"describe the task\""};
  if (has("empty message"))
    return {"The message is empty.", "orc " + op + " " + id + " \"text\""};
  if (has("missing argument")) {
    auto *c = find_command(e.op);
    string args = c ? c->args : "";
    string what = args.find("PROMPT") != string::npos ? "a prompt"
                  : args.find("ID TEXT") != string::npos ? "a job ID and a message"
                  : args.find("TEXT") != string::npos ? "a message"
                  : args.find("ID") != string::npos ? "a job ID"
                  : "more arguments";
    return {"orc " + op + " needs " + what + ".", usage_of(e.op), "usage"};
  }
  if (has("unexpected argument") || has("missing value for") || has("expected one text argument") ||
      has("unexpected command") || has("invalid number"))
    return {capitalize(clean(m, false)), usage_of(e.op), "usage"};
  if (has("invalid base"))
    return {"Git does not know the commit " + clean(m.substr(m.find(": ") + 2), false) + ".", "orc help run"};
  if (has("SSH coordinator") || has("SSH request") || has("SSH response") || has("oversized SSH"))
    return {capitalize(clean(m, false)), "orc login   (shows your server, then check that ssh to it works)"};
  if (has("has ever joined")) {
    string s = m.substr(0, m.find(", see orc workers"));
    return {capitalize(clean(s, false)), "orc workers"};
  }
  if (m == "missing token")
    return {"orc " + op + " only works inside a job. To answer a job yourself, use orc reply.", "orc reply " + id + " \"text\""};
  if (has("agent access denied"))
    return {"Inside a job, orc can only read jobs and post messages (agent access denied).", "orc help reply"};
  if (has("cannot read Orc configuration"))
    return {"Cannot read this folder's Orc settings.", "run orc inside the Git checkout, or pass --project NAME"};
  if (has("unknown operation"))
    return {"The server does not understand '" + op + "'. It may run an older orc.", "orc doctor"};
  return {capitalize(clean(m, false)), ""};
}

size_t edit_distance(const string &a, const string &b) {
  std::vector<std::vector<size_t>> d(a.size() + 1, std::vector<size_t>(b.size() + 1, 0));
  for (size_t i = 0; i <= a.size(); ++i)
    d[i][0] = i;
  for (size_t j = 0; j <= b.size(); ++j)
    d[0][j] = j;
  for (size_t i = 1; i <= a.size(); ++i)
    for (size_t j = 1; j <= b.size(); ++j) {
      size_t cost = a[i - 1] == b[j - 1] ? 0 : 1;
      d[i][j] = std::min({d[i - 1][j] + 1, d[i][j - 1] + 1, d[i - 1][j - 1] + cost});
      if (i > 1 && j > 1 && a[i - 1] == b[j - 2] && a[i - 2] == b[j - 1])
        d[i][j] = std::min(d[i][j], d[i - 2][j - 2] + 1);
    }
  return d[a.size()][b.size()];
}
} // namespace

Style detect_style(bool verbose) {
  Style s;
  s.verbose = verbose;
  s.tty = isatty(STDOUT_FILENO) == 1;
  s.color = s.tty && env("NO_COLOR").empty() && env("TERM") != "dumb";
  s.unicode = false;
  for (auto key : {"LC_ALL", "LC_CTYPE", "LANG"}) {
    string v = env(key);
    if (v.empty())
      continue;
    for (auto &c : v)
      c = char(std::tolower(static_cast<unsigned char>(c)));
    s.unicode = v.find("utf-8") != string::npos || v.find("utf8") != string::npos;
    break;
  }
  bool sized = false;
  if (s.tty) {
    winsize ws{};
    if (ioctl(STDOUT_FILENO, TIOCGWINSZ, &ws) == 0 && ws.ws_col > 0) {
      s.width = ws.ws_col;
      s.height = ws.ws_row > 0 ? ws.ws_row : 24;
      sized = true;
    } else
      s.width = 80;
  }
  if (!sized) {
    // Piped output keeps a fixed width so it is stable, unless COLUMNS says otherwise.
    auto columns = env("COLUMNS");
    int n = 0;
    auto [p, ec] = std::from_chars(columns.data(), columns.data() + columns.size(), n);
    if (!columns.empty() && ec == std::errc{} && p == columns.data() + columns.size())
      s.width = n;
  }
  s.width = std::clamp(s.width, 20, 1000);
  return s;
}

char32_t next_codepoint(std::string_view s, size_t &i) {
  auto c = static_cast<unsigned char>(s[i]);
  if (c < 0x80) {
    ++i;
    return c;
  }
  int n;
  char32_t cp;
  if ((c & 0xE0) == 0xC0) {
    n = 1;
    cp = c & 0x1F;
  } else if ((c & 0xF0) == 0xE0) {
    n = 2;
    cp = c & 0x0F;
  } else if ((c & 0xF8) == 0xF0) {
    n = 3;
    cp = c & 0x07;
  } else {
    ++i;
    return 0xFFFD;
  }
  if (s.size() - i <= size_t(n)) {
    ++i;
    return 0xFFFD;
  }
  for (int k = 1; k <= n; ++k) {
    auto b = static_cast<unsigned char>(s[i + k]);
    if ((b & 0xC0) != 0x80) {
      ++i;
      return 0xFFFD;
    }
    cp = (cp << 6) | (b & 0x3F);
  }
  const char32_t least = n == 1 ? 0x80 : n == 2 ? 0x800 : 0x10000;
  if (cp < least || cp > 0x10FFFF || (cp >= 0xD800 && cp <= 0xDFFF)) {
    ++i;
    return 0xFFFD;
  }
  i += size_t(n) + 1;
  return cp;
}

void put_utf8(string &out, char32_t cp) {
  if (cp < 0x80)
    out += char(cp);
  else if (cp < 0x800) {
    out += char(0xC0 | (cp >> 6));
    out += char(0x80 | (cp & 0x3F));
  } else if (cp < 0x10000) {
    out += char(0xE0 | (cp >> 12));
    out += char(0x80 | ((cp >> 6) & 0x3F));
    out += char(0x80 | (cp & 0x3F));
  } else {
    out += char(0xF0 | (cp >> 18));
    out += char(0x80 | ((cp >> 12) & 0x3F));
    out += char(0x80 | ((cp >> 6) & 0x3F));
    out += char(0x80 | (cp & 0x3F));
  }
}

int codepoint_width(char32_t c) {
  if (c < 0x20 || (c >= 0x7F && c < 0xA0))
    return 0;
  if (c < 0x300)
    return 1;
  if (within(zero_width, c))
    return 0;
  return within(wide, c) ? 2 : 1;
}

string clean(std::string_view s, bool multiline) {
  string out;
  out.reserve(s.size());
  size_t i = 0;
  while (i < s.size()) {
    auto c = static_cast<unsigned char>(s[i]);
    if (c == 0x1B) {
      i = skip_escape(s, i);
      continue;
    }
    if (c < 0x80) {
      ++i;
      if (c == '\n')
        out += multiline ? "\n" : " ";
      else if (c == '\t')
        out += multiline ? "    " : " ";
      else if (c == '\r')
        continue;
      else if (c < 0x20 || c == 0x7F) {
        out += '^';
        out += c == 0x7F ? '?' : char(c + 64);
      } else
        out += char(c);
      continue;
    }
    char32_t cp = next_codepoint(s, i);
    if (cp >= 0x80 && cp < 0xA0) {
      // C1 controls, including the single-byte forms of CSI and OSC.
      if (cp == 0x9B)
        i = skip_csi(s, i);
      else if (cp == 0x90 || cp == 0x98 || cp == 0x9D || cp == 0x9E || cp == 0x9F)
        i = skip_string(s, i);
      continue;
    }
    if (bidi_control(cp))
      continue;
    if (cp == 0x2028 || cp == 0x2029) {
      out += multiline ? "\n" : " ";
      continue;
    }
    put_utf8(out, cp);
  }
  return out;
}

int text_width(std::string_view s) {
  int w = 0;
  size_t i = 0;
  while (i < s.size())
    w += codepoint_width(next_codepoint(s, i));
  return w;
}

string fit(std::string_view s, int width, bool unicode) {
  if (width <= 0)
    return "";
  if (text_width(s) <= width)
    return string(s);
  const string dots = unicode ? "…" : "...";
  const int dw = unicode ? 1 : 3;
  if (width <= dw)
    return string(size_t(width), '.');
  string out;
  int w = 0;
  size_t i = 0;
  while (i < s.size()) {
    size_t start = i;
    int cw = codepoint_width(next_codepoint(s, i));
    if (w + cw > width - dw)
      break;
    out.append(s.substr(start, i - start));
    w += cw;
  }
  while (!out.empty() && out.back() == ' ')
    out.pop_back();
  return out + dots;
}

string pad(std::string_view s, int width) {
  return string(s) + string(size_t(std::max(0, width - text_width(s))), ' ');
}

std::vector<string> wrap(std::string_view text, int width) {
  width = std::max(width, 8);
  std::vector<string> out;
  size_t pos = 0;
  for (;;) {
    const size_t nl = text.find('\n', pos);
    std::string_view line = text.substr(pos, nl == std::string_view::npos ? std::string_view::npos : nl - pos);
    size_t i = 0;
    while (i < line.size() && line[i] == ' ')
      ++i;
    const string indent(line.substr(0, std::min<size_t>(i, size_t(width / 2))));
    string cur = indent;
    int cw = int(indent.size());
    bool fresh = true;
    while (i < line.size()) {
      size_t j = line.find(' ', i);
      if (j == std::string_view::npos)
        j = line.size();
      std::string_view word = line.substr(i, j - i);
      i = j;
      while (i < line.size() && line[i] == ' ')
        ++i;
      if (word.empty())
        continue;
      int ww = text_width(word);
      if (!fresh && cw + 1 + ww > width) {
        out.push_back(cur);
        cur = indent;
        cw = int(indent.size());
        fresh = true;
      }
      while (cw + ww > width) {
        size_t n = cut_at(word, width - cw);
        out.push_back(cur + string(word.substr(0, n)));
        cur = indent;
        cw = int(indent.size());
        word.remove_prefix(n);
        ww = text_width(word);
      }
      if (word.empty())
        continue;
      if (!fresh) {
        cur += ' ';
        ++cw;
      }
      cur += string(word);
      cw += ww;
      fresh = false;
    }
    while (!cur.empty() && cur.back() == ' ')
      cur.pop_back();
    out.push_back(cur);
    if (nl == std::string_view::npos)
      break;
    pos = nl + 1;
  }
  return out;
}

string first_line(const string &text) {
  for (const auto &raw : split(clean(text, true), '\n')) {
    string line;
    bool space = false;
    for (char c : raw) {
      if (c == ' ') {
        space = !line.empty();
        continue;
      }
      if (space)
        line += ' ';
      space = false;
      line += c;
    }
    if (!line.empty())
      return line;
  }
  return "";
}

string title_of(const string &prompt, bool unicode) {
  string line = headline(prompt);
  if (line.empty())
    return "Chat"; // only a chat can start without a task
  if (nonblank_lines(prompt) > 1)
    line += unicode ? " …" : " ...";
  return line;
}

string paint(const Style &st, std::string_view sgr, std::string_view text) {
  if (!st.color || sgr.empty() || text.empty())
    return string(text);
  return "\x1b[" + string(sgr) + "m" + string(text) + "\x1b[0m";
}

long now_seconds() {
  return long(std::chrono::duration_cast<std::chrono::seconds>(
                  std::chrono::system_clock::now().time_since_epoch())
                  .count());
}

string ago(const string &t, long now) {
  const long v = to_long(t);
  if (v <= 0)
    return "";
  const long d = now - v;
  if (d >= 86400L * 30) {
    std::time_t when = std::time_t(v);
    std::tm local{};
    localtime_r(&when, &local);
    char buf[16];
    std::strftime(buf, sizeof buf, "%Y-%m-%d", &local);
    return buf;
  }
  return ago_seconds(d);
}

string span(long s) {
  if (s < 0)
    s = 0;
  if (s < 60)
    return to_string(s) + "s";
  if (s < 3600)
    return to_string(s / 60) + "m" + (s % 60 ? " " + to_string(s % 60) + "s" : string());
  if (s < 86400)
    return to_string(s / 3600) + "h" + (s % 3600 / 60 ? " " + to_string(s % 3600 / 60) + "m" : string());
  return to_string(s / 86400) + "d" + (s % 86400 / 3600 ? " " + to_string(s % 86400 / 3600) + "h" : string());
}

const std::vector<Command> &commands() {
  static const std::vector<Command> list = {
      {"login", "Set up", "[USER@SERVER]", "Use a server, once per computer", "orc login [USER@SERVER]",
       "Needs SSH to it without a password. Installs or updates orc there, so repeat it after an upgrade.\n"
       "On its own it shows the server. Without one, jobs run on this computer.",
       "orc login ubuntu@192.0.2.1"},
      {"init", "Set up", "[NAME]", "Use orc in this Git repository, once per project",
       "orc init [NAME] [--here] [--local]",
       "NAME is the folder's name unless you give one.\n"
       "  --here    run jobs on this computer too, not only on the server\n"
       "  --local   do not use the server",
       "orc init"},
      {"chat", "Start", "[MESSAGE]", "Talk to an agent, in its own worktree or in your project folder",
       "orc chat [--from ID] [--agent NAME] [--model NAME] [--machine NAME] [--base COMMIT]\n"
       "         [--auto] [--no-worktree] [--request-id KEY] [MESSAGE]",
       "  --from ID   new chat from saved work, prompt and report. No private harness transcript.\n"
       "  --auto      the agent goes on without asking you for approval, as far as it supports that\n"
       "  --no-worktree\n"
       "              work in the project folder itself, without a branch of its own to merge.\n"
       "              Uses this computer unless --machine names another\n"
       "It stays until you close it. Leave with Ctrl-b d and return with orc attach ID, from any computer\n"
       "that uses the same server. An agent nobody talks to ends after an hour. The conversation stays.",
       "orc chat \"How does the parser work?\""},
      {"run", "Start", "PROMPT", "Give an agent a job, in its own worktree and branch",
       "orc run [--agent NAME] [--model NAME] [--machine NAME] [--base COMMIT]\n"
       "        [--requires TAG,TAG] [--request-id KEY] [--parent ID] [--private] PROMPT",
       "Uncommitted changes are not included. Put a prompt that starts with a dash after --.\n"
       "  --agent NAME       an agent that a worker offers, see orc workers\n"
       "  --model NAME       a model by the agent's own name for it.\n"
       "                     Without it the agent picks its default\n"
       "  --machine NAME     run on that machine, see orc workers\n"
       "  --base COMMIT      start from another commit or branch, not your current one\n"
       "  --requires TAGS    every tag must match the worker, for example gpu,cuda\n"
       "  --request-id KEY   repeat a lost submission safely with the same key\n"
       "  --parent ID        the earlier job that this one continues\n"
       "  --private          hide the job from other jobs' mailboxes",
       "orc run \"Add tests for the parser\""},
      {"stop", "Start", "ID", "Stop a queued or running job", "orc stop ID",
       "A chat only loses its running agent. Its files are saved and it stays open.", "orc stop 12"},
      {"retry", "Start", "ID", "Run a finished, failed or stopped job again", "orc retry ID",
       "Starts over with the same prompt. It can use model usage again.",
       "orc retry 12"},
      {"status", "Look", "", "What needs you, what is running, free machines", "orc status [--brief] [--verbose]",
       "  --brief   active project titles only. Automatic inside an agent.", "orc status"},
      {"usage", "Look", "", "Project usage by harness, model and worker", "orc usage [--json]",
       "Elapsed time includes idle chat time. Tokens are reported only by compatible harnesses.", "orc usage"},
      {"title", "More", "ID TEXT", "Share a short assignment title in this project", "orc title ID TEXT",
       "Other agents can see this title in status. Empty text clears it.", "orc title 12 'Fix parser'"},
      {"workspace", "Look", "ID [diff|path]", "What changed so far in its worktree, or where that is",
       "orc workspace ID [diff|path]",
       "Default diff, which includes uncommitted tracked edits. Path supports --json.",
       "orc workspace 12"},
      {"log", "Look", "[--limit N]", "All jobs, newest first", "orc log [--limit N]",
       "A terminal shows the newest 20. Piped output and --json list every job unless --limit is given.",
       "orc log --limit 50"},
      {"show", "Look", "ID", "Read one job: its report, messages and runs", "orc show ID [--prompt] [--verbose]",
       "  --prompt    print the whole prompt\n"
       "  --verbose   include events, sessions, commits and internal fields",
       "orc show 12"},
      {"diff", "Look", "ID", "What the job changed", "orc diff ID [--stat]",
       "Compares the job's branch with the commit it started from. Gets the branch from the server if needed.\n"
       "  --stat   only the files and how much changed",
       "orc diff 12"},
      {"watch", "Look", "ID", "What the agent says and does, from the start, then live",
       "orc watch ID [--run RUN] [--tail BYTES]",
       "Prints everything so far and goes on until the job ends. Ctrl-C only stops watching.\n"
       "Piped output is the exact bytes. A terminal gets them without control sequences.\n"
       "  --run RUN      an earlier run, see orc show ID\n"
       "  --tail BYTES   only the last BYTES bytes so far, 1 to 1048576",
       "orc watch 12"},
      {"attach", "Look", "ID", "Open a chat, or take over a job's conversation", "orc attach ID [--yes | --resolve]",
       "A job that is still working is stopped first. Its conversation goes on with its files, and\n"
       "your changes are saved to its branch when you leave the agent. Ctrl-b d leaves it running.\n"
       "  --yes       stop a running job without asking\n"
       "  --resolve   merge your current commit into its branch and ask the agent to sort out the conflicts",
       "orc attach 12"},
      {"reply", "Decide", "ID TEXT", "Answer an agent, or go on with a job that has ended",
       "orc reply ID TEXT [--note | --answer] [--request-id KEY]",
       "A waiting agent continues with your answer. After the job has ended a new one starts from\n"
       "its changes, with the same agent and machine, and gets TEXT, the earlier task and its report.\n"
       "While the job works this only saves a note on it. The agent is not told.\n"
       "--note only saves text. --answer requires an open question. Neither starts a job.\n"
       "Inside a job, \"$ORC_BIN\" reply TEXT posts to the job's own thread.",
       "orc reply 12 \"Yes, keep the public API\"\norc reply 12 \"Now add a test for it\""},
      {"merge", "Decide", "ID", "Merge the job into your current branch and close it", "orc merge ID",
       "Your checkout must have no uncommitted changes. If there is a conflict, nothing changes.\n"
       "It does not push.",
       "orc merge 12"},
      {"close", "Decide", "ID [TEXT]", "Finish with a job without merging it", "orc close ID [TEXT]",
       "The branch stays, and TEXT is saved with the job. Puts a failed or lost job away too.\n"
       "Closing a chat ends its agent, saves its files on the branch and then removes its worktree.\n"
       "orc attach brings both back.", "orc close 12 \"Solved differently\""},
      {"block", "More", "ID TEXT", "Pause a running job with a note", "orc block ID TEXT",
       "Inside a job, orc block TEXT asks the human and waits for orc reply.",
       "orc block 12 \"Hold off on the database change\""},
      {"workers", "More", "", "Machines, free slots and last heartbeat", "orc workers [--verbose]", "",
       "orc workers"},
      {"doctor", "More", "", "Which project and server this is, and whether they are healthy",
       "orc doctor [--verbose]", "Checks the database, backup, disk and version. --verbose adds what the server supports.",
       "orc doctor"},
      {"version", "More", "", "Version of this orc", "orc version [--verbose]", "", "orc version"},
      {"worker", "Services", "-- PROGRAM", "Run jobs on this machine, usually as a service",
       "orc worker [--name NAME] [--agent NAMES] [--tags TAGS] [--concurrency N] [--once]\n"
       "          [--chats] [--join] [--host SSH_ALIAS] [--drain] [--push] [--timeout SECONDS]\n"
       "          [--machine-slots N] [--gpu-slots N]\n"
       "          [--connect USER@SERVER] [--save COMMAND] [--auto-merge --check PROGRAM]\n"
       "          -- PROGRAM ARGS...",
       "An argument that is exactly {prompt} becomes the job's prompt.\n"
       "  --chats   open sessions for a person too. The program must support ORC_CHAT and ORC_RESUME.\n"
       "  --join    only register what this machine offers\n"
       "  --save    a shell command that brings files back to the worktree after each session",
       "orc worker --name desk --agent sim -- python3 experiment.py {prompt}"},
      {"serve", "Services", "", "Server end of an SSH connection",
       "orc serve [--worker NAME | --mailbox] [--project NAME]",
       "orc uses it over SSH. Reads one JSON request per line.", "orc serve --mailbox --project my-app"},
      {"memo", "Inside a job", "TEXT", "Save this job's report for the human", "orc memo [ID] TEXT",
       "The human reads it in orc status and orc show, and it goes into the commit.",
       "\"$ORC_BIN\" memo \"Done: tests pass\""},
  };
  return list;
}

const Command *find_command(const string &word) {
  for (const auto &c : commands())
    if (word == c.name)
      return &c;
  return nullptr;
}

string closest_command(const string &typo) {
  if (typo.empty() || typo.size() > 40)
    return "";
  std::vector<string> names{"help"};
  for (const auto &c : commands())
    names.push_back(c.name);
  for (const auto &n : names)
    if (typo.size() >= 2 && n.starts_with(typo))
      return n;
  string best;
  size_t best_d = 3;
  for (const auto &n : names) {
    size_t d = edit_distance(typo, n);
    if (d < best_d && d < n.size()) {
      best_d = d;
      best = n;
    }
  }
  return best;
}

void print_help(std::ostream &out, const Style &st, const string &topic, bool all) {
  if (!topic.empty()) {
    auto *c = find_command(topic);
    require(c != nullptr, "unknown command: " + topic);
    out << paint(st, "1", c->usage) << "\n\n" << c->summary << ".\n";
    if (*c->details)
      out << c->details << '\n';
    out << '\n' << paint(st, "1", "Example") << "\n  " << c->example << '\n';
    return;
  }
  auto say = [&](const char *text) {
    for (auto &line : wrap(text, st.width))
      out << line << '\n';
  };
  say("orc hands work to coding agents. Each gets its own worktree and branch, and reports back. You read, "
      "question and merge.");
  std::vector<const char *> groups{"Set up", "Start", "Look", "Decide"};
  if (all)
    groups.insert(groups.end(), {"More", "Services", "Inside a job"});
  for (const char *g : groups) {
    out << '\n' << paint(st, "1", g) << '\n';
    const int room = st.width - 24;
    for (const auto &c : commands()) {
      if (string(c.group) != g)
        continue;
      const string left = string(c.name) + (*c.args ? string(" ") + c.args : string());
      out << "  " << pad(left, 20) << "  " << (room >= 16 ? fit(c.summary, room, st.unicode) : string(c.summary)) << '\n';
    }
    if (string(g) == "Inside a job") {
      out << "  " << pad("block TEXT", 20) << "  Ask the human and wait for the answer\n";
      out << "  " << pad("reply TEXT", 20) << "  Post to this job's thread\n";
    }
  }
  out << '\n';
  if (all)
    say("Options: --json  --project NAME  --local  --verbose");
  say(all ? "orc help COMMAND explains one command."
          : "orc help COMMAND explains one command. orc help --all lists setup and maintenance too.");
}

ErrorContext &error_context() {
  static ErrorContext context;
  return context;
}

string error_text(const string &message) {
  if (error_context().raw)
    return "orc: " + message + "\n";
  const bool color = isatty(STDERR_FILENO) == 1 && env("NO_COLOR").empty() && env("TERM") != "dumb";
  const Hint h = explain(message, error_context());
  string out = (color ? string("\x1b[1;31morc:\x1b[0m ") : string("orc: ")) + h.sentence + "\n";
  if (!h.fix.empty())
    out += "  " + h.label + ": " + h.fix + "\n";
  return out;
}

// Scale by elapsed time, not tokens. A missing token count is not a zero.
static void render_usage(std::ostream &out, const Style &st, const Rows &rows) {
  if (rows.empty()) {
    out << "No runs yet.\n";
    return;
  }
  out << "Elapsed time includes idle time. Tokens are reported input / output.\n";
  const long largest = std::max(1L, to_long(rows.front().at("seconds")));
  const int width = std::clamp(st.width / 5, 4, 28);
  auto tokens = [](const Row &r) {
    return double(to_long(r.at("input_tokens"))) + to_long(r.at("output_tokens"));
  };
  double peak = 1;
  for (const auto &r : rows)
    peak = std::max(peak, tokens(r));
  auto bar = [&](double fraction, const string &color) {
    const int n = fraction > 0 ? std::clamp(int(fraction * width), 1, width) : 0;
    return paint(st, color, pad(string(n, '#'), width));
  };
  for (const auto &r : rows) {
    const auto seconds = to_long(r.at("seconds"));
    out << paint(st, "1", clean(r.at("agent"), false)) << "  "
        << (r.at("model").empty() ? "default" : clean(r.at("model"), false)) << " @ " << clean(r.at("worker"), false)
        << "   runs " << r.at("runs") << "   active " << r.at("active") << '\n'
        << "  time    " << bar(double(seconds) / largest, "36") << "  " << span(seconds) << '\n'
        << "  tokens  " << bar(tokens(r) / peak, "32") << "  ";
    if (r.at("metered") == "0")
      out << "unreported";
    else
      out << r.at("input_tokens") << " / " << r.at("output_tokens") << "  (" << r.at("metered") << "/"
          << r.at("runs") << " measured)";
    out << '\n';
  }
}

void render(std::ostream &out, const Style &st, const View &v, const Rows &rows) {
  const string &op = v.op;
  if (op == "usage")
    render_usage(out, st, rows);
  else if (op == "active") {
    if (rows.empty())
      out << "No shared assignments.\n";
    for (const auto &r : rows)
      out << fit(clean(r.at("id") + "  " + pad(r.at("status"), 9) + " " + r.at("agent") + "  " + r.at("title"), false),
                 st.width, st.unicode) << '\n';
  } else if (op == "title")
    out << (rows.at(0).at("title").empty() ? "Title cleared.\n" : "Title shared with project agents.\n");
  else if (op == "list")
    render_list(out, st, v, rows);
  else if (op == "show")
    render_show(out, st, v, rows);
  else if (op == "status" || op == "doctor")
    render_status(out, st, v, rows);
  else if (op == "workers")
    render_workers(out, st, v, rows);
  else
    render_ack(out, st, v, rows);
}

void render_version(std::ostream &out, const Style &st) {
  out << "orc " << ORC_VERSION << '\n';
  if (st.verbose) {
    const Row info = build_info();
    for (const auto &[k, val] : info)
      if (k != "version")
        out << paint(st, "2", pad(k, 9)) << "  " << val << '\n';
  }
}

void render_intro(std::ostream &out, const Style &st) {
  out << "This folder is not an Orc project.\n"
      << "  " << pad("Make it one:", 16) << "orc init\n"
      << "  " << pad("Use another:", 16) << "orc status --project NAME\n\n";
  print_help(out, st, "");
}

string plain_lines(string &rest, std::string_view bytes) {
  rest += bytes;
  string out;
  size_t start = 0;
  for (size_t end; (end = rest.find('\n', start)) != string::npos; start = end + 1) {
    auto line = std::string_view(rest).substr(start, end - start);
    while (line.ends_with('\r'))
      line.remove_suffix(1);
    out += clean(line.substr(line.rfind('\r') + 1), true) + '\n';
  }
  rest.erase(0, start);
  return out;
}

void follow_logs(const Client &c, const Style &st, Row p) {
  const string id = p.at("id");
  const bool raw = !st.tty;
  const bool pinned = !p["run"].empty();
  bool told = false;
  for (;;) {
    auto task = c.ask("show", {{"id", id}});
    require(!task.empty(), "assignment not found");
    if (!pinned)
      p["run"] = get(task.front(), "run");
    if (!p["run"].empty())
      break;
    const string status = get(task.front(), "status");
    require(status == "queued" || status == "running" || status == "blocked" || status == "stopping",
            "job " + id + " ended (" + status + ") before it started a run");
    if (!told) {
      std::cerr << "Waiting for job " << id << " to start. Press Ctrl-C to stop watching.\n";
      told = true;
    }
    std::this_thread::sleep_for(2s);
  }
  const string run = p["run"];
  string rest;
  bool ended = false;
  for (int passes = 0; passes < 2;) {
    c.logs(p, [&](const Row &r) {
      const auto bytes = decode(r.at("chunk"));
      std::cout << (raw ? bytes : plain_lines(rest, bytes));
    });
    if (!ended) {
      auto task = c.ask("show", {{"id", id}});
      ended = task.empty() || get(task.front(), "run") != run || get(task.front(), "run_status") != "running";
    }
    // After the run ends, read once more for output uploaded at the last moment.
    if (ended)
      ++passes;
    std::cout.flush();
    if (!ended)
      std::this_thread::sleep_for(1s);
  }
  if (!raw) {
    if (!rest.empty())
      std::cout << plain_lines(rest, "\n");
    auto task = c.ask("show", {{"id", id}});
    const string status = task.empty() ? "" : clean(get(task.front(), "status"), false);
    std::cout << paint(st, "2", "Run ended" + (status.empty() ? string() : ", job " + id + " is " + status) +
                                    ". Details: orc show " + id)
              << '\n';
  }
  std::cout.flush();
}
} // namespace orc
