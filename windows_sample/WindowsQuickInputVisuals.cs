using System;
using System.Collections.Generic;
using System.Drawing;
using System.Globalization;
using System.Windows.Forms;

namespace ScheduleHelperSample
{
    internal sealed partial class WindowsQuickInput
    {
        private static readonly Color InputBand = Color.FromArgb(233, 243, 239);
        private static readonly Color InputWarning = Color.FromArgb(123, 47, 32);
        private static readonly Color InputWarningSurface = Color.FromArgb(254, 240, 232);
        private readonly List<Label> inputHeadings = new List<Label>();
        private Font inputHeading;
        private Font inputLabel;
        private ImageList inputRows;

        private static void SetPageGrid(TableLayoutPanel page, params SizeType[] rows)
        {
            page.Padding = new Padding(24, 20, 24, 20);
            page.ColumnCount = 1;
            page.RowCount = rows.Length;
            page.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100F));
            foreach (SizeType row in rows)
                page.RowStyles.Add(new RowStyle(row, row == SizeType.Percent ? 100F : 0F));
        }

        private Control SectionIntro(string title, Label summary = null, Button action = null)
        {
            var group = new TableLayoutPanel { AutoSize = true, Dock = DockStyle.Fill, ColumnCount = 2,
                RowCount = summary == null ? 1 : 2, Margin = new Padding(0, 0, 0, 13) };
            group.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100F));
            group.ColumnStyles.Add(new ColumnStyle(SizeType.AutoSize));
            group.RowStyles.Add(new RowStyle(SizeType.AutoSize));
            var heading = new Label { Text = title, AutoSize = true, Margin = new Padding(0, 0, 12, 4) };
            inputHeadings.Add(heading);
            group.Controls.Add(heading, 0, 0);
            if (summary != null)
            {
                summary.Margin = new Padding(0, 0, 10, 0);
                group.RowStyles.Add(new RowStyle(SizeType.AutoSize));
                group.Controls.Add(summary, 0, 1);
            }
            if (action != null)
            {
                action.Anchor = AnchorStyles.Right;
                group.Controls.Add(action, 1, 0);
                if (summary != null) group.SetRowSpan(action, 2);
            }
            return group;
        }

        private static Label SectionLabel(string text)
        {
            return new Label { Text = text, AutoSize = true, Margin = new Padding(0, 9, 0, 5) };
        }

        private static void StyleColumns(ListView list, string[] headers, int[] percentages)
        {
            foreach (string header in headers) list.Columns.Add(header);
            list.ClientSizeChanged += delegate
            {
                int width = Math.Max(1, list.ClientSize.Width - SystemInformation.VerticalScrollBarWidth - 2);
                int remaining = width;
                for (int column = 0; column < headers.Length; column++)
                {
                    int columnWidth = column == headers.Length - 1 ? remaining : width * percentages[column] / 100;
                    list.Columns[column].Width = Math.Max(1, columnWidth);
                    remaining -= columnWidth;
                }
            };
        }

        private void StyleInputWindow()
        {
            NativeVisuals.Apply(this);
            NativeVisuals.Primary(analyze);
            NativeVisuals.Primary(approve);
            NativeVisuals.Primary(reopen);
            NativeVisuals.Primary(openConfirmation);
            foreach (Button button in new[] { analyze, approve, reopen, openConfirmation })
            {
                button.Font = NativeVisuals.Strong;
                button.Padding = new Padding(12, 2, 12, 2);
                button.MinimumSize = new Size(104, 34);
            }
            inputHeading = new Font(Font.FontFamily, 19F, FontStyle.Bold);
            inputLabel = new Font(Font.FontFamily, Font.Size, FontStyle.Bold);
            foreach (Label heading in inputHeadings)
            {
                heading.Font = inputHeading;
                heading.ForeColor = NativeVisuals.Ink;
            }
            BackColor = NativeVisuals.Canvas;
            foreach (TabPage page in tabs.TabPages)
            {
                page.BackColor = NativeVisuals.Canvas;
                page.UseVisualStyleBackColor = false;
            }
            compose.BackColor = results.BackColor = NativeVisuals.Canvas;
            tabs.DrawMode = TabDrawMode.OwnerDrawFixed;
            tabs.Padding = new Point(18, 8);
            tabs.DrawItem += DrawInputTab;

            sources.BackColor = InputBand;
            sources.Padding = new Padding(12);
            sources.Margin = new Padding(0, 0, 0, 5);
            memo.BackColor = Color.White;
            memo.ForeColor = NativeVisuals.Ink;
            memo.BorderStyle = BorderStyle.FixedSingle;
            memo.Margin = new Padding(0, 0, 0, 12);
            sourceSummary.ForeColor = selectionSummary.ForeColor = engineNotice.ForeColor = NativeVisuals.Muted;
            engineNotice.Dock = DockStyle.Fill;
            engineNotice.Margin = new Padding(0, 0, 0, 7);
            referenceNotice.ForeColor = NativeVisuals.Accent;
            referenceNotice.Padding = new Padding(10, 7, 10, 7);
            referenceNotice.BackColor = InputBand;

            inputRows = new ImageList();
            inputRows.ImageSize = new Size(1, 32);
            foreach (ListView list in new[] { proposals, pending, confirmations, registrations })
            {
                list.BackColor = Color.White;
                list.ForeColor = NativeVisuals.Ink;
                list.BorderStyle = BorderStyle.FixedSingle;
                list.Margin = new Padding(0, 3, 0, 12);
                list.SmallImageList = inputRows;
                list.HideSelection = false;
                list.OwnerDraw = true;
                list.DrawColumnHeader += DrawInputColumn;
                list.DrawItem += delegate(object sender, DrawListViewItemEventArgs args) { args.DrawDefault = true; };
                list.DrawSubItem += delegate(object sender, DrawListViewSubItemEventArgs args) { args.DrawDefault = true; };
            }
            foreach (Label label in new[] { notice, resultNotice, inboxNotice, confirmationNotice, historyNotice })
            {
                label.UseMnemonic = false;
                label.Margin = new Padding(0, 0, 0, 8);
            }
        }

        private void DrawInputTab(object sender, DrawItemEventArgs args)
        {
            bool selected = args.Index == tabs.SelectedIndex;
            Rectangle area = args.Bounds;
            using (var fill = new SolidBrush(selected ? InputBand : NativeVisuals.Canvas))
                args.Graphics.FillRectangle(fill, area);
            if (selected)
            {
                using (var rule = new SolidBrush(NativeVisuals.Accent))
                    args.Graphics.FillRectangle(rule, area.X, area.Bottom - 3, area.Width, 3);
            }
            TextRenderer.DrawText(args.Graphics, tabs.TabPages[args.Index].Text, selected ? inputLabel : Font, area,
                selected ? NativeVisuals.Accent : NativeVisuals.Muted,
                TextFormatFlags.HorizontalCenter | TextFormatFlags.VerticalCenter | TextFormatFlags.EndEllipsis);
            if ((args.State & DrawItemState.Focus) != 0)
                ControlPaint.DrawFocusRectangle(args.Graphics, Rectangle.Inflate(area, -3, -3));
        }

        private void DrawInputColumn(object sender, DrawListViewColumnHeaderEventArgs args)
        {
            using (var fill = new SolidBrush(InputBand))
                args.Graphics.FillRectangle(fill, args.Bounds);
            using (var rule = new Pen(NativeVisuals.Line))
                args.Graphics.DrawLine(rule, args.Bounds.Left, args.Bounds.Bottom - 1, args.Bounds.Right, args.Bounds.Bottom - 1);
            Rectangle body = Rectangle.Inflate(args.Bounds, -7, -1);
            TextRenderer.DrawText(args.Graphics, args.Header.Text, inputLabel, body, NativeVisuals.Ink,
                TextFormatFlags.Left | TextFormatFlags.VerticalCenter | TextFormatFlags.EndEllipsis);
        }

        private void StyleSourceCard(Button card, bool add)
        {
            card.AutoSize = false;
            card.FlatStyle = FlatStyle.Flat;
            card.UseVisualStyleBackColor = false;
            card.BackColor = add ? NativeVisuals.Canvas : Color.White;
            card.ForeColor = add ? NativeVisuals.Accent : NativeVisuals.Ink;
            card.FlatAppearance.BorderColor = add ? NativeVisuals.Accent : NativeVisuals.Line;
            card.FlatAppearance.MouseOverBackColor = InputBand;
            card.FlatAppearance.MouseDownBackColor = NativeVisuals.Line;
            card.Margin = new Padding(0, 0, 9, 0);
            card.Size = new Size(add ? 115 : 149, 107);
            card.Padding = new Padding(5);
        }

        private void UpdateInputSummaries(bool ready)
        {
            int textCount = request != null && request.Input.Length > 0 ? 1 : 0;
            int total = textCount + images.Count + documents.Count;
            if (total == 0)
                sourceSummary.Text = "Ctrl+V로 캡처나 텍스트를 붙여넣거나 파일을 추가하세요.";
            else
                sourceSummary.Text = "저장된 원본 " + total.ToString(CultureInfo.InvariantCulture) + "개 · 이 PC에 보관";
            selectionSummary.Text = ready
                ? "남은 제안 " + proposals.Items.Count.ToString(CultureInfo.InvariantCulture) +
                    "건 · 등록 선택 " + proposals.CheckedItems.Count.ToString(CultureInfo.InvariantCulture) + "건"
                : "";
        }

        private static void StyleStatus(Label label, string message, bool error)
        {
            label.Visible = message.Length > 0;
            label.Padding = message.Length == 0 ? Padding.Empty : new Padding(10, 6, 10, 6);
            label.Text = message;
            label.ForeColor = error ? InputWarning : NativeVisuals.Accent;
            label.BackColor = error ? InputWarningSurface : InputBand;
        }

        private void ReleaseInputVisuals()
        {
            if (inputRows != null) { inputRows.Dispose(); inputRows = null; }
            if (inputHeading != null) { inputHeading.Dispose(); inputHeading = null; }
            if (inputLabel != null) { inputLabel.Dispose(); inputLabel = null; }
        }
    }
}
