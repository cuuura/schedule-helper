using System;
using System.Collections.Generic;
using System.Drawing;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Text;
using System.Windows.Forms;

namespace ScheduleHelperSample
{
internal sealed partial class WorkspaceDashboard : TabControl
{
    private readonly TaskStore store;
    private readonly Action<long> openInput;

    private readonly TabPage overview = new TabPage("통합 현황"), management = new TabPage("업무 관리"),
                             dayPage = new TabPage("일자별 업무"), briefPage = new TabPage("브리핑"),
                             annualPage = new TabPage("연간 업무"), historyPage = new TabPage("업무 기록"),
                             reviewPage = new TabPage("확인함"), settingsPage = new TabPage("설정");
    private readonly TableLayoutPanel month =
        new TableLayoutPanel { Dock = DockStyle.Fill, ColumnCount = 7, RowCount = 7 };
    private readonly Label caption = new Label { AutoSize = true, Padding = new Padding(4, 7, 4, 0) };
    private readonly ListView[] lanes = new ListView[4];
    private readonly ListView daily = List("일정", "날짜"),
                              annual = List("예상 업무", "구분", "관측 근거", "준비 시점", "상태"),
                              history = List("시각", "업무", "기록"), review = List("종류", "확인할 항목", "날짜");
    private readonly TabPage inboxPage = new TabPage("미처리 자료함");
    private readonly ListView inboxRows = List("원본 자료", "첨부", "상태");
    private readonly Label briefing =
        new Label { Dock = DockStyle.Fill, Padding = new Padding(20), AutoSize = false };
    private readonly ComboBox yearBasis = new ComboBox { DropDownStyle = ComboBoxStyle.DropDownList, Width = 105 };
    private readonly TabPage calendarPage = new TabPage("달력"), boardPage = new TabPage("업무 진행판");
    private string calendarSignature;
    private readonly NumericUpDown year =
        new NumericUpDown { Minimum = 1901, Maximum = 9900, Width = 82, Value = ScheduleClock.Today.Year };
    private readonly ComboBox category = new ComboBox { DropDownStyle = ComboBoxStyle.DropDownList, Width = 116,
        AccessibleName = "업무 구분 필터" };
    private bool rebuildingCategories;
    private readonly TextBox query = new TextBox { Width = 160, AccessibleName = "업무 검색" };
    private readonly TextBox chat =
        new TextBox { Dock = DockStyle.Top, Multiline = true, Height = 86, AccessibleName = "AI에 보낼 업무 자료" };
    private readonly TextBox conversation =
        new TextBox { Dock = DockStyle.Fill, Multiline = true, ReadOnly = true, ScrollBars = ScrollBars.Vertical };
    private readonly Panel sidebar = new Panel { Dock = DockStyle.Right, Width = 245, Padding = new Padding(8) };
    private DateTime viewing = ScheduleClock.Today;
    private DateTime? selectedDay;
    private readonly Panel settings =
        new Panel { Dock = DockStyle.Fill, AutoScroll = true, Padding = new Padding(15) };
    private readonly FlowLayoutPanel settingsActions = Actions();
    private readonly string[] states = { "할 일", "하는 중", "기다리는 중", "끝남" };
    internal WorkspaceDashboard(TaskStore store, Control editor, Action quick, Action confirmations, Action inbox,
                                Action<long> openInput)
    {
        this.store = store;
        this.openInput = openInput;
        Dock = DockStyle.Fill;
        StyleNavigation();
        var insightsPage = new TabPage("검색·습관·보고");
        TabPages.AddRange(new[] { overview, calendarPage, boardPage, management, dayPage, briefPage, annualPage,
                                  historyPage, reviewPage, inboxPage, insightsPage, settingsPage });
        var insights = new WorkspaceInsights(store, Font, RefreshViews);
        insightsPage.Controls.Add(insights);
        management.Controls.Add(editor);
        var overviewLayout = CreateNavigationLayout(overview);
        var calendarLayout = CreateNavigationLayout(calendarPage);
        var boardLayout = CreateNavigationLayout(boardPage);
        var top = Actions();
        top.BackColor = Color.White;
        top.Padding = new Padding(9, 5, 9, 5);
        top.Name = "workspaceToolbar";
        Multiline = true;
        caption.Font = NativeVisuals.Heading;
        caption.Padding = new Padding(2, 1, 10, 1);
        top.Controls.Add(caption);
        Button(top, "◀", delegate { MoveMonth(-1); });
        Button(top, "▶", delegate { MoveMonth(1); });
        Button(top, "오늘", delegate {
            viewing = ScheduleClock.Today;
            RefreshViews();
        });
        Button(top, "빠른 입력", quick);
        Button(top, "간략 / 상세", delegate {
            store.SetWorkspaceSetting("board_details",
                                      store.WorkspaceSetting("board_details") == "on" ? "off" : "on");
            RefreshViews();
        });
        Button(top, "AI 대화", delegate { SetConversationVisible(!sidebar.Visible); });
        top.Controls.Add(new Label { Text = "검색", AutoSize = true, Padding = new Padding(0, 6, 0, 0) });
        top.Controls.Add(query);
        top.Controls.Add(category);
        category.Items.Add("전체 구분");
        category.SelectedIndex = 0;
        category.SelectedIndexChanged += delegate { if (!rebuildingCategories) RefreshViews(); };
        query.TextChanged += delegate
        {
            RefreshViews();
        };
        var body = new TableLayoutPanel { Dock = DockStyle.Fill, ColumnCount = 1, RowCount = 2 };
        body.RowStyles.Add(new RowStyle(SizeType.Percent, 61));
        body.RowStyles.Add(new RowStyle(SizeType.Percent, 39));
        for (int i = 0; i < 7; i++)
            month.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100f / 7));
        month.RowStyles.Add(new RowStyle(SizeType.Absolute, 25));
        for (int i = 0; i < 6; i++)
            month.RowStyles.Add(new RowStyle(SizeType.Percent, 100f / 6));
        body.Controls.Add(month, 0, 0);
        body.Padding = new Padding(9, 0, 7, 5);
        var board = new TableLayoutPanel { Dock = DockStyle.Fill, ColumnCount = 4, RowCount = 1 };
        for (int i = 0; i < 4; i++)
        {
            board.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 25));
            lanes[i] = List(states[i]);
            lanes[i].AccessibleName = states[i];
            var lane = lanes[i];
            lane.SelectedIndexChanged += delegate
            {
                if (lane.SelectedItems.Count == 1)
                {
                    chatTask = (SampleTask)lane.SelectedItems[0].Tag;
                    chatTarget.Text = "선택 업무 · " + chatTask.Title;
                }
            };
            lane.DoubleClick += delegate
            {
                EditSelected(lane);
            };
            board.Controls.Add(CreateLane(i,lane), i, 0);
        }
        body.Controls.Add(board, 0, 1);
        var overviewContent = new Panel { Dock = DockStyle.Fill };
        overviewContent.Controls.Add(body);
        overviewContent.Controls.Add(sidebar);
        overviewLayout.Controls.Add(top, 0, 0);
        overviewLayout.Controls.Add(overviewContent, 0, 1);
        var chatActions = Actions();
        var chatHeader = Actions();
        chatHeader.Controls.Add(new Label { AutoSize = true, Text = "AI 대화", Font = NativeVisuals.Heading,
            Padding = new Padding(0,0,5,0) });
        Button(chatActions, "분석 준비", delegate {
            if (String.IsNullOrWhiteSpace(chat.Text))
                return;
            long id = store.CreateAiRequest(chat.Text);
            conversation.AppendText("나  " + chat.Text + Environment.NewLine + "자료함 #" + id + " · 분석 대기" +
                                    Environment.NewLine);
            chat.Clear();
            openInput(id);
        });
        Button(chatHeader, "접기", delegate { SetConversationVisible(false); });
        Button(chatActions, "선택 업무에 질문", delegate { BeginChat(null); });
        Button(chatActions, "변경 되돌리기", UndoLastChat);
        Button(chatHeader, "새 대화", delegate {
            store.SetWorkspaceSetting("chat_session", Guid.NewGuid().ToString("N"));
            RefreshChatHistory();
        });
        sidebar.BackColor = NativeVisuals.Canvas;
        sidebar.Padding = new Padding(10);
        conversation.BorderStyle = BorderStyle.None;
        conversation.BackColor = NativeVisuals.Canvas;
        conversation.ForeColor = NativeVisuals.Ink;
        chat.Height = 66;
        chatActions.Dock = DockStyle.Bottom;
        chat.Dock = DockStyle.Bottom;
        sidebar.Controls.Add(conversation);
        sidebar.Controls.Add(chatTarget);
        sidebar.Controls.Add(chatHeader);
        sidebar.Controls.Add(chat);
        sidebar.Controls.Add(chatActions);
        string chatPreference = store.WorkspaceSetting("chat_panel");
        sidebar.Visible = chatPreference == "open" || (chatPreference != "closed" && Width >= 900);
        Resize += delegate {
            if (!IsHandleCreated) return;
            string preference = store.WorkspaceSetting("chat_panel");
            if (preference == null) sidebar.Visible = Width >= 900;
        };
        dayPage.Controls.Add(daily);
        var dayTools = Actions();
        Button(dayTools, "모든 날짜", delegate {
            selectedDay = null;
            RefreshViews();
        });
        dayPage.Controls.Add(dayTools);
        briefPage.Controls.Add(briefing);
        historyPage.Controls.Add(history);
        var historyTools = Actions();
        Button(historyTools, "업무 보관함",
               delegate { using (var f = new WindowsTaskArchive(store, Font, RefreshViews)) f.ShowDialog(this); });
        historyPage.Controls.Add(historyTools);
        var annualTools = Actions();
        annualTools.Controls.Add(year);
        yearBasis.Items.AddRange(new[] { "달력 연도", "학사 연도", "회계 연도" });
        yearBasis.SelectedIndex = 0;
        yearBasis.SelectedIndexChanged += delegate
        {
            RefreshViews();
        };
        annualTools.Controls.Add(yearBasis);
        year.ValueChanged += delegate
        {
            RefreshViews();
        };
        Button(annualTools, "업무일지 가져오기", delegate { Import(false); });
        Button(annualTools, "학사일정 가져오기", delegate { Import(true); });
        foreach (string label in new[] { "올해도 진행", "아직 모름", "올해 해당 없음" })
        {
            string choice = label;
            Button(annualTools, label, delegate { Decide(choice); });
        }
        Button(annualTools, "AI로 이관 초안", DraftImport);
        annualPage.Controls.Add(annual);
        annualPage.Controls.Add(annualTools);
        var reviewTools = Actions();
        Button(reviewTools, "날짜·승인 확인", confirmations);
        Button(reviewTools, "미처리 자료함", inbox);
        Button(reviewTools, "선택 열기", OpenReview);
        review.DoubleClick += delegate
        {
            OpenReview();
        };
        reviewPage.Controls.Add(review);
        reviewPage.Controls.Add(reviewTools);
        var inboxTools = Actions();
        Action reopen = delegate {
            if (inboxRows.SelectedItems.Count == 1)
                openInput((long)inboxRows.SelectedItems[0].Tag);
        };
        Button(inboxTools, "선택 자료 열기", reopen);
        Button(inboxTools, "빠른 입력", quick);
        inboxRows.DoubleClick += delegate { reopen(); };
        inboxPage.Controls.Add(inboxRows);
        inboxPage.Controls.Add(inboxTools);
        settings.Controls.Add(settingsActions);
        settingsPage.Controls.Add(settings);
        Button(settingsActions, "업무·백업 관리", delegate { SelectedTab = management; });
        Button(settingsActions, "AI 승인 설정", confirmations);
        string[] months = Enumerable.Range(1, 12).Select(m => m + "월").ToArray();
        foreach (string period in new[] { "학사", "회계" })
        {
            string key = period + "_start_month";
            int m;
            if (!Int32.TryParse(store.WorkspaceSetting(key), out m) || m < 1 || m > 12)
                m = 3;
            AddChoice(period + "연도 시작", months, m - 1,
                      delegate(int i) { store.SetWorkspaceSetting(key, (i + 1).ToString()); });
        }
        SelectedIndexChanged += delegate
        {
            if (SelectedTab == overview)
            {
                overviewLayout.Controls.Add(top, 0, 0);
                body.Controls.Add(month, 0, 0);
                body.Controls.Add(board, 0, 1);
            }
            else if (SelectedTab == calendarPage)
            {
                calendarLayout.Controls.Add(month, 0, 1);
                calendarLayout.Controls.Add(top, 0, 0);
            }
            else if (SelectedTab == boardPage)
            {
                boardLayout.Controls.Add(board, 0, 1);
                boardLayout.Controls.Add(top, 0, 0);
            }
            RefreshViews();
        };
    }

    private static TableLayoutPanel CreateNavigationLayout(TabPage page)
    {
        var layout = new TableLayoutPanel { Dock = DockStyle.Fill, RowCount = 2, ColumnCount = 1 };
        layout.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
        layout.RowStyles.Add(new RowStyle(SizeType.AutoSize));
        layout.RowStyles.Add(new RowStyle(SizeType.Percent, 100));
        page.Controls.Add(layout);
        return layout;
    }

    internal void AddSetting(string title, Action action)
    {
        Button(settingsActions, title, action);
    }
    internal void AddChoice(string title, string[] choices, int index, Action<int> changed)
    {
        settingsActions.Controls.Add(new Label { Text = title, AutoSize = true, Padding = new Padding(4, 6, 0, 0) });
        var select = new ComboBox { DropDownStyle = ComboBoxStyle.DropDownList, AccessibleName = title, Width = 140 };
        select.Items.AddRange(choices);
        select.SelectedIndex = index;
        settingsActions.Controls.Add(select);
        select.SelectedIndexChanged += delegate
        {
            Run(delegate { changed(select.SelectedIndex); });
        };
    }
    internal void ShowQueueCounts(int confirmations, int unprocessed)
    {
        reviewPage.Text = "확인함 " + confirmations;
        inboxPage.Text = "미처리 자료함 " + unprocessed;
    }

    internal void ShowReviews()
    {
        SelectedTab = reviewPage;
        RefreshViews();
    }
    private static ListView List(params string[] titles)
    {
        var view = new ListView { Dock = DockStyle.Fill, View = View.Details, FullRowSelect = true,
                                  HideSelection = false, MultiSelect = false };
        foreach (string t in titles)
            view.Columns.Add(t, titles.Length == 1 ? 260 : 180);
        return view;
    }
    private static FlowLayoutPanel Actions()
    {
        return new FlowLayoutPanel { Dock = DockStyle.Top, AutoSize = true, WrapContents = true,
                                     Padding = new Padding(3) };
    }
    private void Button(Control host, string title, Action action)
    {
        var button = new Button { Text = title, AutoSize = true };
        button.Click += delegate
        {
            Run(action);
        };
        NativeVisuals.Apply(button);
        if (title == "빠른 입력" || title == "선택 업무에 질문") NativeVisuals.Primary(button);
        host.Controls.Add(button);
    }
    private void Run(Action action)
    {
        try
        {
            action();
        }
        catch (Exception e)
        {
            MessageBox.Show(this, e.Message, "업무 비서", MessageBoxButtons.OK, MessageBoxIcon.Information);
        }
    }
    private void MoveMonth(int months)
    {
        viewing = viewing.AddMonths(months);
        RefreshViews();
    }
    private static void Row(ListView view, object tag, params string[] cells)
    {
        var item = new ListViewItem(cells);
        item.Tag = tag;
        view.Items.Add(item);
    }
    internal void RefreshViews()
    {
        RefreshViews(null, null);
    }

    internal void RefreshViews(WorkdayCalendar calendarSettings,
                               IReadOnlyDictionary<long, TaskPlanDetail> planSnapshot)
    {
        if (lanes[3] == null)
            return;
        var tasks = store.List();
        var due = store.ListDeadlineDates();
        var progress = store.ListBoardStates();
        string term = query.Text.Trim();
        var visible =
            tasks.Where(t => t.Title.IndexOf(term, StringComparison.CurrentCultureIgnoreCase) >= 0).ToList();
        if (sidebar.Visible)
            RefreshChatHistory();
        if (SelectedTab == overview || SelectedTab == calendarPage || SelectedTab == boardPage)
        {
            var displayPlans = planSnapshot ?? store.ReadTaskPlans();
            var categoryNames = new[] { "전체 구분" }.Concat(displayPlans.Values.Select(p => p.Category)
                .Where(c => !String.IsNullOrWhiteSpace(c)).Distinct().OrderBy(c => c)).ToArray();
            if (!category.Items.Cast<string>().SequenceEqual(categoryNames))
            {
                string previousCategory = category.SelectedItem as string;
                rebuildingCategories = true;
                try
                {
                    category.Items.Clear();
                    category.Items.AddRange(categoryNames);
                    category.SelectedIndex = Math.Max(0, Array.IndexOf(categoryNames, previousCategory));
                }
                finally { rebuildingCategories = false; }
            }
            if (category.SelectedIndex > 0)
                visible = visible.Where(t => displayPlans.ContainsKey(t.Id) &&
                    displayPlans[t.Id].Category == (string)category.SelectedItem).ToList();
            var calendar = calendarSettings ?? store.ReadWorkdayCalendar();
            bool detailed = store.WorkspaceSetting("board_details") == "on";
            var selection =
                lanes.Select(l => l.SelectedItems.Count == 1 ? ((SampleTask)l.SelectedItems[0].Tag).Id : -1L)
                    .ToArray();
            foreach (var lane in lanes)
                lane.Items.Clear();
            foreach (var task in visible)
            {
                if (task.CompletedUtc.HasValue &&
                    task.CompletedUtc.Value.ToKoreanTime().Date < ScheduleClock.Today.AddDays(-6))
                    continue;
                string state;
                progress.TryGetValue(task.Id, out state);
                int i = task.CompletedUtc.HasValue ? 3 : Math.Max(0, Array.IndexOf(states, state));
                DateTime date;
                bool hasDue = due.TryGetValue(task.Id, out date);
                string title = task.Title + (hasDue ? " · " + date.ToString("M/d") : "");
                TaskPlanDetail plan;
                if (displayPlans.TryGetValue(task.Id, out plan))
                {
                    if (hasDue && !task.CompletedUtc.HasValue &&
                        calendar.Classify(ScheduleClock.Now, date, plan.DueTime) == DeadlineStatus.Overdue)
                        title = "초과 · " + title;
                    if (detailed)
                        title +=
                            "  " + plan.Category + " " + plan.Condition +
                            (plan.InternalDue.HasValue ? " · 내부 " + plan.InternalDue.Value.ToString("M/d") : "");
                }
                Row(lanes[i], task, title);
                if (selection[i] == task.Id)
                    lanes[i].Items[lanes[i].Items.Count - 1].Selected = true;
            }
            for (int i=0; i<lanes.Length; i++)
                laneLabels[i].Text = states[i] + "   " + lanes[i].Items.Count;
            BuildCalendar(visible, due);
        }
        if (SelectedTab == dayPage)
        {
            daily.Items.Clear();
            foreach (var entry in CalendarEntries(visible, due)
                         .Where(e => !selectedDay.HasValue || e.Key == selectedDay.Value)
                         .OrderBy(e => e.Key))
                Row(daily, null, entry.Value, TaskStore.CalendarDate(entry.Key));
        }
        if (SelectedTab == briefPage)
        {
            var active = visible.Where(t => !t.CompletedUtc.HasValue).ToList();
            var calendar = calendarSettings ?? store.ReadWorkdayCalendar();
            var plans = planSnapshot ?? store.ReadTaskPlans();
            DateTime now = ScheduleClock.Now;
            var late =
                active
                    .Where(t =>
                           {
                               DateTime date;
                               TaskPlanDetail plan;
                               return due.TryGetValue(t.Id, out date) &&
                                      calendar.Classify(now, date,
                                                        plans.TryGetValue(t.Id, out plan) ? plan.DueTime : null) ==
                                          DeadlineStatus.Overdue;
                           })
                    .ToList();
            var upcoming = active.Where(t => due.ContainsKey(t.Id) && due[t.Id] >= ScheduleClock.Today &&
                                             due[t.Id] < ScheduleClock.Today.AddDays(7));
            briefing.Text =
                ScheduleClock.Today.ToString("yyyy년 M월 d일") + " 업무 브리핑\n\n미완료 " + active.Count +
                "건 · 마감 초과 " + late.Count + "건\n" + String.Join("\n", late.Select(t => "• " + t.Title)) +
                "\n\n이번 주 마감\n" +
                String.Join(
                    "\n", upcoming.OrderBy(t => due[t.Id]).Select(t => due[t.Id].ToString("M/d") + "   " + t.Title));
        }
        if (SelectedTab == annualPage)
        {
            AnnualCandidate previous =
                annual.SelectedItems.Count > 0 ? (AnnualCandidate)annual.SelectedItems[0].Tag : null;
            annual.Items.Clear();
            foreach (var c in VisibleCandidates())
                Row(annual, c, c.Title, c.Category,
                    c.ObservationYears + "년 관측 · " + c.Observed.ToString("yyyy/MM/dd") + " " + c.Anchor,
                    TaskStore.CalendarDate(c.Preparation), c.State);
            if (previous != null)
                foreach (ListViewItem item in annual.Items)
                {
                    var c = (AnnualCandidate)item.Tag;
                    if (c.Title == previous.Title && c.Category == previous.Category && c.Year == previous.Year)
                        item.Selected = true;
                }
        }
        if (SelectedTab == historyPage)
        {
            history.Items.Clear();
            foreach (var r in store.ListHistory())
                Row(history, null,
                    DateTime.Parse(r[0], null, DateTimeStyles.RoundtripKind).ToKoreanTime().ToString("g"), r[1],
                    r[2]);
        }
        if (SelectedTab == inboxPage)
        {
            long selected = inboxRows.SelectedItems.Count == 1 ? (long)inboxRows.SelectedItems[0].Tag : -1L;
            inboxRows.BeginUpdate();
            try
            {
                inboxRows.Items.Clear();
                foreach (var record in store.ListPendingAiRequests().Where(r => !r.IsReady))
                {
                    string title = record.Input.Replace('\n', ' ').Replace('\r', ' ').Trim();
                    if (title.Length == 0)
                        title = "첨부 자료 #" + record.Id;
                    Row(inboxRows, record.Id, title, "캡처 " + record.ImageCount + "장 · 파일 " + record.DocumentCount + "개",
                        record.AnalysisFailed ? "재시도 대기" : "분석 대기");
                    if (record.Id == selected)
                        inboxRows.Items[inboxRows.Items.Count - 1].Selected = true;
                }
            }
            finally { inboxRows.EndUpdate(); }
        }
        if (SelectedTab == reviewPage)
        {
            var selectedReview = review.SelectedItems.Count == 1 ? ReviewIdentity(review.SelectedItems[0]) : null;
            review.Items.Clear();
            foreach (var h in store.ListHabitProposals().Where(h => h.State == "pending"))
                Row(review, h, "학습 제안", h.Title, h.IntervalDays + "일 간격");
            foreach (var d in store.ImportDrafts())
                Row(review, d, "이관 초안", d[3] == "ready" ? "초안 검토" : "분석 재시도", "");
            foreach (var a in store.ListAnnualCancellationConfirmations())
                Row(review, a, "전환 업무 취소", a.Title, a.Year.ToString());
            foreach (var c in store.ChatRows().Where(x => x[8] == "review" || x[8] == "pending"))
                Row(review, new ChatRow(c), "AI 대화 · " + ChatState(c[8]), c[2] + " · " + c[4], c[7] ?? "");
            foreach (var waiting in store.ListWaitingReviews(ScheduleClock.Today))
                Row(review, waiting, "대기 재확인", waiting.Title, TaskStore.CalendarDate(waiting.RecheckDate));
            foreach (var c in store.AnnualCandidates(ScheduleClock.Today.Year)
                         .Where(c => !c.TaskId.HasValue && c.State != "올해 해당 없음"))
                Row(review, c, "예상 업무", c.Title, TaskStore.CalendarDate(c.Preparation));
            foreach (var r in store.ListPendingAiRequests().Where(r => r.IsReady))
            {
                if (r.Proposals.Count == 0)
                    Row(review, r, "참고 자료 확인", store.ReadAiReferenceReason(r.Id) ?? "추출된 업무 없음", "");
                foreach (var proposal in r.Proposals.Where(p => !p.IsApproved))
                    Row(review, r, proposal.DateStatus == AiDateStatus.Inferred ? "추정 날짜" : "등록 확인",
                        proposal.Title,
                        proposal.DueDate.HasValue ? TaskStore.CalendarDate(proposal.DueDate.Value) : "");
            }
            if (selectedReview != null)
                foreach (ListViewItem item in review.Items)
                    if (ReviewIdentity(item) == selectedReview) { item.Selected = true; break; }
        }
    }
    private static string ReviewIdentity(ListViewItem item)
    {
        object tag = item.Tag;
        string key;
        if (tag is HabitProposal) key = ((HabitProposal)tag).Id.ToString();
        else if (tag is string[]) key = ((string[])tag)[0];
        else if (tag is AnnualCancellationConfirmation) key = ((AnnualCancellationConfirmation)tag).TaskId.ToString();
        else if (tag is ChatRow) key = ((ChatRow)tag).Value[0];
        else if (tag is AnnualCandidate) key = ((AnnualCandidate)tag).Category;
        else if (tag is AiRegistrationRequest) key = ((AiRegistrationRequest)tag).Id.ToString();
        else key = tag.ToString();
        return key + "\t" + String.Join("\t", item.SubItems.Cast<ListViewItem.ListViewSubItem>().Select(c => c.Text));
    }

    private IEnumerable<KeyValuePair<DateTime, string>> CalendarEntries(List<SampleTask> tasks,
                                                                        IReadOnlyDictionary<long, DateTime> due)
    {
        var plans = store.ReadTaskPlans();
        var checks = store
                         .WorkspaceRows(
                             "SELECT task_id,recheck_date FROM task_board WHERE state=? AND recheck_date IS NOT NULL",
                             2, TaskStore.WaitingState)
                         .ToDictionary(r => Int64.Parse(r[0]), r => TaskStore.ParseCalendar(r[1]));
        foreach (var task in tasks)
        {
            DateTime date;
            if (due.TryGetValue(task.Id, out date))
                yield return new KeyValuePair<DateTime, string>(date, "마감 · " + task.Title);
            if (task.CompletedUtc.HasValue)
                continue;
            TaskPlanDetail plan;
            if (plans.TryGetValue(task.Id, out plan))
            {
                if (plan.InternalDue.HasValue)
                    yield return new KeyValuePair<DateTime, string>(plan.InternalDue.Value, "내부 · " + task.Title);
                if (plan.SuggestedStart.HasValue)
                    yield return new KeyValuePair<DateTime, string>(plan.SuggestedStart.Value,
                                                                    "착수 · " + task.Title);
            }
            if (checks.TryGetValue(task.Id, out date))
                yield return new KeyValuePair<DateTime, string>(date, "재확인 · " + task.Title);
        }
        foreach (var e in store.AcademicEvents())
            yield return new KeyValuePair<DateTime, string>(TaskStore.ParseCalendar(e[1]), "학사 · " + e[0]);
        foreach (var c in store.AnnualCandidates(viewing.Year)
                     .Where(c => !c.TaskId.HasValue && c.State != "올해 해당 없음"))
            yield return new KeyValuePair<DateTime, string>(c.Preparation, "예상 · " + c.Title);
    }
    private void BuildCalendar(List<SampleTask> tasks, IReadOnlyDictionary<long, DateTime> due)
    {
        var entries = CalendarEntries(tasks, due).OrderBy(e => e.Key).ToArray();
        string signature =
            new System.Web.Script.Serialization.JavaScriptSerializer { MaxJsonLength = Int32.MaxValue }.Serialize(
                new { year = viewing.Year, month = viewing.Month, today = ScheduleClock.Today.DayOfYear,
                      entries = entries.Select(e => new[] { TaskStore.CalendarDate(e.Key), e.Value }).ToArray() });
        if (calendarSignature == signature)
            return;
        calendarSignature = signature;
        month.SuspendLayout();
        try
        {
            while (month.Controls.Count > 0)
                month.Controls[0].Dispose();
            caption.Text = viewing.ToString("yyyy년 M월");
            var titles = entries.ToLookup(e => e.Key, e => e.Value);
            for (int day = 0; day < 7; day++)
                month.Controls.Add(new Label { Text = new[] { "월", "화", "수", "목", "금", "토", "일" }[day],
                                               Dock = DockStyle.Fill, TextAlign = ContentAlignment.MiddleCenter },
                                   day, 0);
            DateTime first = new DateTime(viewing.Year, viewing.Month, 1);
            DateTime start = first.AddDays(-(((int)first.DayOfWeek + 6) % 7));
            for (int i = 0; i < 42; i++)
            {
                DateTime date = start.AddDays(i);
                var items = titles[date].ToArray();
                var cell = new CalendarCell(date, viewing.Month, items);
                dayTip.SetToolTip(cell, String.Join(Environment.NewLine, items));
                cell.Click += delegate
                {
                    selectedDay = date;
                    SelectedTab = dayPage;
                    RefreshViews();
                };
                month.Controls.Add(cell, i % 7, i / 7 + 1);
            }
        }
        finally
        {
            month.ResumeLayout();
        }
    }
    private void EditSelected(ListView view)
    {
        if (view.SelectedItems.Count == 1)
            EditTask((SampleTask)view.SelectedItems[0].Tag);
    }
    internal void EditTask(SampleTask task, bool enterWaiting = false)
    {

        using (var dialog = new Form { Text = task.Title, Width = 480, Height = 410,
                                       StartPosition = FormStartPosition.CenterParent })
        {
            var form = new FlowLayoutPanel { Dock = DockStyle.Fill, FlowDirection = FlowDirection.TopDown,
                                             Padding = new Padding(8) };
            var state = new ComboBox { DropDownStyle = ComboBoxStyle.DropDownList, Width = 230 };
            state.Items.AddRange(states);
            string current;
            store.ListBoardStates().TryGetValue(task.Id, out current);
            state.SelectedItem = enterWaiting ? TaskStore.WaitingState : current ?? states[0];
            var date = new DateTimePicker { ShowCheckBox = true, Checked = false, Format = DateTimePickerFormat.Short,
                                            AccessibleName = "대기 재확인 날짜" };
            var previous =
                store.WorkspaceRows("SELECT recheck_date FROM task_board WHERE task_id=?", 1, task.Id.ToString())
                    .FirstOrDefault();
            if (previous != null && previous[0] != null)
            {
                date.Value = TaskStore.ParseCalendar(previous[0]);
                date.Checked = true;
            }
            Button(form, "업무 상세 · 내부 마감", delegate { TaskPlanEditor.Show(dialog, store, task); });
            if (task.CompletedUtc.HasValue)
                Button(form, "업무 다시 열기", delegate {
                    store.ReopenCompleted(task);
                    dialog.DialogResult = DialogResult.Cancel;
                    dialog.Close();
                    RefreshViews();
                });
            form.Controls.Add(state);
            form.Controls.Add(new Label { Text = "대기 재확인 날짜", AutoSize = true });
            form.Controls.Add(date);
            var archive = new Button { Text = "보관하기", AutoSize = true, DialogResult = DialogResult.Ignore };
            var cancelAnnual = new Button { Text = "업무 취소…", AutoSize = true, DialogResult = DialogResult.Abort,
                                            Visible = !task.CompletedUtc.HasValue };
            form.Controls.Add(archive);
            form.Controls.Add(cancelAnnual);
            var ok = new Button { Enabled = !task.CompletedUtc.HasValue, Text = "변경 확인",
                                  DialogResult = DialogResult.OK, AutoSize = true };
            form.Controls.Add(ok);
            dialog.Controls.Add(form);
            var answer = dialog.ShowDialog(this);
            if (answer == DialogResult.Ignore)
            {
                store.ArchiveTask(task.Id);
                RefreshViews();
                return;
            }
            if (answer == DialogResult.Abort)
            {
                if (MessageBox.Show(this, task.Title + " 업무를 취소할까요?", "업무 취소", MessageBoxButtons.YesNo) ==
                    DialogResult.Yes)
                    store.CancelOrdinaryTask(task.Id);
                RefreshViews();
                return;
            }
            if (answer != DialogResult.OK)
                return;
            if (state.SelectedIndex == 3)
                store.Complete(task.Id);
            else store.SetBoardDetails(task.Id,(string)state.SelectedItem,null,date.Checked?date.Value.Date:(DateTime?)null);
        }
        RefreshViews();
    }
    private void OpenReview()
    {
        if (review.SelectedItems.Count != 1)
            return;
        object tag = review.SelectedItems[0].Tag;
        if (tag is HabitProposal)
        {
            WorkspaceInsights.ReviewHabitProposal(this, store, (HabitProposal)tag);
            RefreshViews();
        }
        else if (tag is string[])
            ContinueImportDraft((string[])tag);
        else if (tag is AnnualCancellationConfirmation)
        {
            var c = (AnnualCancellationConfirmation)tag;
            var decision = MessageBox.Show(
                this, c.Title + " 업무가 올해 다시 올 수 있나요?\n예 · 다시 올 수 있음   아니요 · 올해 더 없음",
                "전환 업무 취소 확인", MessageBoxButtons.YesNoCancel);
            if (decision != DialogResult.Cancel)
                store.ResolveAnnualCancellation(c.TaskId, decision == DialogResult.Yes);
            RefreshViews();
        }
        else if (tag is ChatRow)
            OpenChatRow(((ChatRow)tag).Value);
        else if (tag is WaitingReviewItem)
            ReviewWaitingTask((WaitingReviewItem)tag);
        else if (tag is AnnualCandidate)
        {
            year.Value = ScheduleClock.Today.Year;
            SelectedTab = annualPage;
            foreach (ListViewItem row in annual.Items)
                if (((AnnualCandidate)row.Tag).Title == ((AnnualCandidate)tag).Title &&
                    ((AnnualCandidate)row.Tag).Category == ((AnnualCandidate)tag).Category)
                {
                    row.Selected = true;
                    row.EnsureVisible();
                    break;
                }
        }
        else if (tag is AiRegistrationRequest)
            openInput(((AiRegistrationRequest)tag).Id);
    }
    private IEnumerable<AnnualCandidate> VisibleCandidates()
    {
        int selectedYear = (int)year.Value;
        int startMonth = 1;
        if (yearBasis.SelectedIndex > 0 &&
            (!Int32.TryParse(
                 store.WorkspaceSetting((yearBasis.SelectedIndex == 1 ? "학사" : "회계") + "_start_month"),
                 out startMonth) ||
             startMonth < 1 || startMonth > 12))
            startMonth = 3;
        DateTime start = new DateTime(selectedYear, startMonth, 1), end = start.AddYears(1);
        var forecasts = store.AnnualCandidates(selectedYear).AsEnumerable();
        if (startMonth != 1)
            forecasts = forecasts.Concat(store.AnnualCandidates(selectedYear + 1));
        return forecasts.Where(c => c.Preparation >= start && c.Preparation < end).OrderBy(c => c.Preparation);
    }
    private void Decide(string choice)
    {
        if (annual.SelectedItems.Count != 1)
            return;
        var selected = (AnnualCandidate)annual.SelectedItems[0].Tag;
        store.DecideAnnual(selected.Year, selected, choice);
        RefreshViews();
    }
    private void Import(bool academic, string draft = null, long? draftId = null)
    {
        using (var dialog = new Form { Text = academic ? "학사일정 가져오기" : "업무일지 가져오기", Width = 720,
                                       Height = 420, StartPosition = FormStartPosition.CenterParent })
        {
            var text = new TextBox { Dock = DockStyle.Fill, Multiline = true, AcceptsTab = true,
                                     ScrollBars = ScrollBars.Both, WordWrap = false };
            text.Text = draft ?? "";
            var label = new Label { Dock = DockStyle.Top, AutoSize = true,
                                    Text = academic ? "일정명 · 날짜(yyyy-MM-dd)를 탭으로 구분하세요."
                                                    : "업무명 · 관측일(yyyy-MM-dd) · 구분 · 기준 학사일정을 탭으로 " +
                                                      "구분하세요. 기준이 없으면 빈 칸으로 두세요." };
            var actions = Actions();
            Button(actions, "TSV 파일 열기", delegate {
                using (var fd =
                           new OpenFileDialog { Filter = "표준 업무 양식|*.tsv;*.txt" }) if (fd.ShowDialog(dialog) ==
                                                                                             DialogResult.OK)
                    text.Text = File.ReadAllText(fd.FileName, Encoding.UTF8);
            });
            Button(actions, "양식 저장", delegate {
                using (var template =
                           new SaveFileDialog {
                               Filter = "표준 업무 양식|*.tsv", FileName = academic ? "학사일정.tsv" : "업무일지.tsv"
                           }) if (template.ShowDialog(dialog) == DialogResult.OK)
                    WorkspaceDataFiles.WriteTemplate(template.FileName, academic);
            });
            var save = new Button { Text = "검토한 행 가져오기", AutoSize = true, DialogResult = DialogResult.OK };
            actions.Controls.Add(save);
            dialog.Controls.Add(text);
            dialog.Controls.Add(actions);
            dialog.Controls.Add(label);
            if (dialog.ShowDialog(this) != DialogResult.OK)
                return;
            var rows = WorkspaceDataFiles.ParseTsv(text.Text, academic);
            if (rows.Count == 0)
                return;
            store.ImportCalendarRows(rows, academic, draftId);
            RefreshViews();
        }
    }
}
}
