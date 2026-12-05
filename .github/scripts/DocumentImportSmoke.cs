using System;
using System.Collections.Generic;
using System.Drawing;
using System.Drawing.Imaging;
using System.Globalization;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Text;
using System.Threading.Tasks;
using System.Windows.Forms;
using ScheduleHelperSample;

internal static class DocumentImportSmoke
{
    [STAThread]
    private static int Main(string[] args)
    {
        string directory = Path.Combine(args[0], "document-smoke-" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(directory);
        try
        {
            string[] examples = VerifyLocalDocuments(directory);
            VerifyNativeQuickInput(directory, args[0], examples);
            Console.WriteLine("PASS local document extraction, PDF text, scan fallback and five quick input screenshots");
            return 0;
        }
        finally
        {
            Directory.Delete(directory, true);
        }
    }

    internal static string[] VerifyLocalDocuments(string directory)
    {
        string text = Path.Combine(directory, "원본문서.txt");
        File.WriteAllText(text, "회의자료 제출 2028-05-12", new UTF8Encoding(true));
        Require(Read(text).ExtractedText.Contains("회의자료 제출"), "UTF-8 body");
        string tsv = Path.Combine(directory, "표.tsv");
        File.WriteAllText(tsv, "업무\t기한\n요약 제출\t2028-05-12", Encoding.GetEncoding(949));
        Require(Read(tsv).ExtractedText.Contains("요약 제출\t2028-05-12"), "CP949 TSV");

        const string word = "http://schemas.openxmlformats.org/wordprocessingml/2006/main";
        string docx = WriteArchive(directory, "문서.docx", "word/document.xml",
            "<w:document xmlns:w='" + word + "'><w:body><w:p><w:r><w:t>교내 안전표 제출</w:t><w:tab/><w:t>2028-05-12</w:t></w:r></w:p></w:body></w:document>");
        Require(Read(docx).ExtractedText == "교내 안전표 제출\t2028-05-12", "DOCX local body");

        string hwpx = WriteArchive(directory, "공문.hwpx",
            "Contents/section10.xml", HancomSection("운영계획서 제출"),
            "Contents/section2.xml", HancomSection("업무 공문 안내"));
        Require(Read(hwpx).ExtractedText == "업무 공문 안내\n운영계획서 제출", "HWPX section number ordering");

        const string sheet = "http://schemas.openxmlformats.org/spreadsheetml/2006/main";
        const string relationships = "http://schemas.openxmlformats.org/officeDocument/2006/relationships";
        string xlsx = WriteArchive(directory, "계획.xlsx",
            "xl/workbook.xml", "<workbook xmlns='" + sheet + "' xmlns:r='" + relationships +
                "'><sheets><sheet name='일정' r:id='work'/><sheet name='외부' r:id='external'/></sheets></workbook>",
            "xl/_rels/workbook.xml.rels", "<Relationships xmlns='http://schemas.openxmlformats.org/package/2006/relationships'>" +
                "<Relationship Id='work' Type='" + relationships + "/worksheet' Target='worksheets/sheet1.xml'/>" +
                "<Relationship Id='external' Type='" + relationships + "/worksheet' Target='https://example.invalid/evil.xml' TargetMode='External'/></Relationships>",
            "xl/sharedStrings.xml", "<sst xmlns='" + sheet + "'><si><r><t>검토표 </t></r><r><t>제출</t></r></si></sst>",
            "xl/styles.xml", "<styleSheet xmlns='" + sheet + "'><cellXfs><xf numFmtId='14'/></cellXfs></styleSheet>",
            "xl/worksheets/sheet1.xml", "<worksheet xmlns='" + sheet + "'><sheetData><row>" +
                "<c r='A1' t='s'><v>0</v></c><c r='C1' s='0'><v>61</v></c><c r='D1'><f>12+30</f><v>42</v></c>" +
                "</row></sheetData></worksheet>");
        ImportedDocument workbook = Read(xlsx);
        Require(workbook.Status == "partial" && workbook.ExtractedText.Contains("검토표 제출\t\t1900-03-01\t42") &&
            !workbook.ExtractedText.Contains("12+30"), "XLSX internal relationships, dates and saved formula result");

        string hwp = Path.Combine(directory, "구형.hwp");
        File.WriteAllBytes(hwp, new byte[] { 0xd0, 0xcf, 0x11, 0xe0 });
        Require(Read(hwp).Status == "unprocessed", "binary HWP capture fallback");
        string unsafeXml = WriteArchive(directory, "dtd.docx", "word/document.xml",
            "<!DOCTYPE document [<!ENTITY file SYSTEM 'file:///C:/Windows/win.ini'>]>" +
            "<document xmlns='" + word + "'><t>&file;</t></document>");
        Require(Read(unsafeXml).Status == "unprocessed", "external XML entity refused");
        string unsafeArchive = WriteArchive(directory, "traversal.docx", "../outside.txt", "blocked",
            "word/document.xml", "<document xmlns='" + word + "'><t>document</t></document>");
        Require(Read(unsafeArchive).Status == "unprocessed", "ZIP traversal refused");
        string deeplyNested = WriteArchive(directory, "nested.docx", "word/document.xml",
            "<document xmlns='" + word + "'>" + String.Concat(Enumerable.Repeat("<nested>", 100)) +
            "<t>over limit</t>" + String.Concat(Enumerable.Repeat("</nested>", 100)) + "</document>");
        Require(Read(deeplyNested).Status == "unprocessed", "XML nesting ceiling");
        string oversized = Path.Combine(directory, "큰문서.txt");
        using (var file = File.Create(oversized)) file.SetLength(TaskStore.MaxAiDocumentBytes + 1L);
        bool rejected = false;
        try { Read(oversized); }
        catch (InvalidDataException) { rejected = true; }
        Require(rejected, "original size ceiling");
        string longText = Path.Combine(directory, "긴본문.txt");
        File.WriteAllText(longText, new String('A', 7499) + "\ud83d\udc4dmore");
        ImportedDocument limited = Read(longText);
        Require(limited.Status == "partial" && limited.ExtractedText.Length == 7499, "bounded text preserves whole surrogate pair");
        return new[] { docx, hwpx, xlsx };
    }

    private static void VerifyNativeQuickInput(string directory, string artifact, string[] examples)
    {
        string pdf = WritePdf(directory, "문자 공문.pdf", "BT /F1 14 Tf 45 155 Td (Synthetic due 2028-05-12) Tj ET");
        ImportedDocument result = Read(pdf);
        Require(result.Status == "extracted" && result.ExtractedText.Contains("Synthetic due 2028-05-12"), "offline PDF text");
        string scanned = WritePdf(directory, "이미지 공문.pdf", "q 1 0 0 1 80 80 cm BI /W 1 /H 1 /CS /RGB /BPC 8 ID ABC EI Q");
        Require(Read(scanned).Status == "unprocessed", "image PDF capture fallback");

        Application.EnableVisualStyles();
        string[] screenshots = Enumerable.Range(1, 5).Select(index =>
        {
            string path = Path.Combine(directory, "캡처-" + index + ".png");
            using (var screenshot = new Bitmap(120, 70))
            {
                using (var graphics = Graphics.FromImage(screenshot))
                {
                    graphics.Clear(Color.WhiteSmoke);
                    graphics.DrawString("Capture " + index, SystemFonts.DefaultFont, Brushes.Black, new PointF(14, 25));
                }
                screenshot.Save(path, ImageFormat.Png);
            }
            return path;
        }).ToArray();

        using (var store = new TaskStore(Path.Combine(directory, "sample.sqlite3")))
        using (var form = new WindowsQuickInput(store, SystemFonts.MessageBoxFont, delegate { }))
        {
            form.Show();
            System.Threading.SynchronizationContext.SetSynchronizationContext(new WindowsFormsSynchronizationContext());
            WaitFor(form.AddSourceFilesAsync(new[] { Path.Combine(directory, "구형.hwp") }));
            AiRegistrationRequest untouched = store.ListPendingAiRequests().Single();
            Require(untouched.DocumentCount == 1 && !Buttons(form).Single(b => b.Text == "분석").Enabled,
                "raw-only source remains saved with analysis unavailable");
            WaitFor(form.AddSourceFilesAsync(new[] { pdf, examples[0] }.Concat(screenshots).ToArray()));
            AiRegistrationRequest saved = store.ListPendingAiRequests().Single();
            Require(saved.DocumentCount == 3 && saved.ImageCount == 5, "mixed document and five captures stored atomically");
            Require(store.ReadAiRequestDocuments(saved.Id).Any(d => d.Data.SequenceEqual(File.ReadAllBytes(pdf))),
                "original PDF persisted byte-for-byte");
            Require(Buttons(form).Any(b => b.Text.Contains("문자 공문.pdf")) && Buttons(form).Any(b => b.Text == "캡처 5"),
                "saved document state and five captures are visible");
            using (var screenshot = new Bitmap(form.Width, form.Height))
            {
                form.DrawToBitmap(screenshot, new Rectangle(Point.Empty, screenshot.Size));
                screenshot.Save(Path.Combine(artifact, "quick-input-document.png"), ImageFormat.Png);
            }
            Require(store.List().Count == 0, "saving sources does not register a task");
            form.Close();
        }
    }

    private static void WaitFor(Task work)
    {
        var elapsed = System.Diagnostics.Stopwatch.StartNew();
        while (!work.IsCompleted && elapsed.Elapsed < TimeSpan.FromSeconds(45))
        {
            Application.DoEvents();
            System.Threading.Thread.Sleep(10);
        }
        Require(work.IsCompleted, "local import finished in time");
        work.GetAwaiter().GetResult();
        Application.DoEvents();
    }

    private static IEnumerable<Button> Buttons(Control root)
    {
        foreach (Control child in root.Controls)
        {
            var button = child as Button;
            if (button != null) yield return button;
            foreach (var nested in Buttons(child)) yield return nested;
        }
    }

    private static ImportedDocument Read(string file)
    {
        var parsed = LocalDocumentImporter.Read(file);
        Require(parsed.Data.SequenceEqual(File.ReadAllBytes(file)), "kept original " + Path.GetExtension(file));
        return parsed;
    }

    private static string HancomSection(string text)
    {
        return "<hs:sec xmlns:hs='http://www.hancom.co.kr/hwpml/2011/section' xmlns:hp='http://www.hancom.co.kr/hwpml/2011/paragraph'>" +
            "<hp:p><hp:run><hp:t>" + text + "</hp:t></hp:run></hp:p></hs:sec>";
    }

    private static string WriteArchive(string directory, string name, params string[] pairs)
    {
        string path = Path.Combine(directory, name);
        using (var output = File.Create(path))
        using (var archive = new ZipArchive(output, ZipArchiveMode.Create))
            for (int index = 0; index < pairs.Length; index += 2)
                using (var writer = new StreamWriter(archive.CreateEntry(pairs[index]).Open(), new UTF8Encoding(false)))
                    writer.Write(pairs[index + 1]);
        return path;
    }

    private static string WritePdf(string directory, string name, string pageContents)
    {
        var bodies = new[]
        {
            "<< /Type /Catalog /Pages 2 0 R >>",
            "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 280 200] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
            "<< /Length " + Encoding.ASCII.GetByteCount(pageContents).ToString(CultureInfo.InvariantCulture) +
                " >>\nstream\n" + pageContents + "\nendstream",
            "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"
        };
        var pdf = new StringBuilder("%PDF-1.4\n");
        var offsets = new List<int>();
        for (int index = 0; index < bodies.Length; index++)
        {
            offsets.Add(pdf.Length);
            pdf.Append(index + 1).Append(" 0 obj\n").Append(bodies[index]).Append("\nendobj\n");
        }
        int xref = pdf.Length;
        pdf.Append("xref\n0 6\n0000000000 65535 f \n");
        foreach (int offset in offsets)
            pdf.Append(offset.ToString("D10", CultureInfo.InvariantCulture)).Append(" 00000 n \n");
        pdf.Append("trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n").Append(xref).Append("\n%%EOF\n");
        string path = Path.Combine(directory, name);
        File.WriteAllText(path, pdf.ToString(), Encoding.ASCII);
        return path;
    }

    private static void Require(bool condition, string message)
    {
        if (!condition) throw new Exception(message);
    }
}
