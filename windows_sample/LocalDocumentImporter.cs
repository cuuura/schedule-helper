using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Text;
using System.Xml;
using System.Xml.Linq;

namespace ScheduleHelperSample
{
    internal sealed class ImportedDocument
    {
        internal readonly string FileName;
        internal readonly byte[] Data;
        internal readonly string ExtractedText;
        internal readonly string Status;
        internal readonly string Detail;

        internal ImportedDocument(string fileName, byte[] data, string extractedText, string status, string detail)
        {
            FileName = fileName;
            Data = data;
            ExtractedText = extractedText;
            Status = status;
            Detail = detail;
        }
    }

    internal static class LocalDocumentImporter
    {
        private const int TextLimit = 7500;
        private const int MaxEntries = 1536;
        private const int MaxXmlBytes = 4 * 1024 * 1024;
        private const int MaxXmlTotalBytes = 16 * 1024 * 1024;
        private static readonly UTF8Encoding Utf8 = new UTF8Encoding(false, true);
        private static readonly string[] DocumentExtensions = { ".txt", ".tsv", ".hwpx", ".docx", ".xlsx", ".hwp", ".pdf" };

        internal static bool IsDocument(string path)
        {
            return Array.Exists(DocumentExtensions, suffix => String.Equals(Path.GetExtension(path), suffix, StringComparison.OrdinalIgnoreCase));
        }

        internal static ImportedDocument Read(string path)
        {
            if (!IsDocument(path)) throw new InvalidDataException("지원하는 원본 파일 형식을 선택하세요.");
            string name = Path.GetFileName(path);
            if (String.IsNullOrWhiteSpace(name) || name.Length > 240 || name.Any(Char.IsControl))
                throw new InvalidDataException("원본 파일 이름을 확인하세요.");
            byte[] data;
            using (var source = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.Read))
            {
                if (source.Length < 1 || source.Length > TaskStore.MaxAiDocumentBytes)
                    throw new InvalidDataException("원본 문서는 20 MiB 이내여야 합니다.");
                data = ReadBounded(source, TaskStore.MaxAiDocumentBytes);
            }
            string extension = Path.GetExtension(path).ToLowerInvariant();
            if (extension == ".hwp")
                return Unprocessed(name, data, "구형 HWP 원본을 보관했습니다. 필요한 본문이나 표는 캡처해서 붙여넣으세요.");
            if (extension == ".pdf")
                return LocalPdfReader.Read(name, data);

            var text = new TextCapture();
            try
            {
                if (extension == ".txt" || extension == ".tsv")
                    text.Add(DecodeText(data));
                else
                {
                    using (var archive = new OfficeArchive(data))
                    {
                        switch (extension)
                        {
                            case ".docx": ReadWord(archive, text); break;
                            case ".hwpx": ReadHancom(archive, text); break;
                            case ".xlsx": ReadWorkbook(archive, text); break;
                        }
                    }
                }
            }
            catch (Exception error)
            {
                if (!(error is InvalidDataException) && !(error is XmlException) && !(error is DecoderFallbackException) &&
                    !(error is NotSupportedException)) throw;
                return Unprocessed(name, data, "지원하는 문서 구조 또는 처리 한도를 확인하지 못했습니다. 필요한 영역을 캡처해서 붙여넣으세요.");
            }

            string extracted = text.ToString();
            if (String.IsNullOrWhiteSpace(extracted))
                return Unprocessed(name, data, "읽을 수 있는 본문이 없습니다. 필요한 영역을 캡처해서 붙여넣으세요.");
            return new ImportedDocument(name, data, extracted, text.Partial ? "partial" : "extracted", text.Partial
                ? "일부 내용만 읽었습니다. 누락된 표·그림·시트 또는 본문은 캡처로 추가하세요."
                : "본문을 로컬에서 읽었습니다.");
        }

        private static ImportedDocument Unprocessed(string name, byte[] bytes, string detail)
        {
            return new ImportedDocument(name, bytes, "", "unprocessed", detail);
        }

        private static byte[] ReadBounded(Stream input, int limit)
        {
            using (var output = new MemoryStream())
            {
                var buffer = new byte[8192];
                int count;
                while ((count = input.Read(buffer, 0, buffer.Length)) != 0)
                {
                    if (output.Length + count > limit) throw new InvalidDataException("원본 처리 한도를 초과했습니다.");
                    output.Write(buffer, 0, count);
                }
                return output.ToArray();
            }
        }

        private static string DecodeText(byte[] bytes)
        {
            string text;
            if (bytes.Length >= 2 && bytes[0] == 255 && bytes[1] == 254)
                text = new UnicodeEncoding(false, true, true).GetString(bytes, 2, bytes.Length - 2);
            else if (bytes.Length >= 2 && bytes[0] == 254 && bytes[1] == 255)
                text = new UnicodeEncoding(true, true, true).GetString(bytes, 2, bytes.Length - 2);
            else if (bytes.Length >= 3 && bytes[0] == 239 && bytes[1] == 187 && bytes[2] == 191)
                text = Utf8.GetString(bytes, 3, bytes.Length - 3);
            else
            {
                try { text = Utf8.GetString(bytes); }
                catch (DecoderFallbackException)
                {
                    text = Encoding.GetEncoding(949, EncoderFallback.ExceptionFallback, DecoderFallback.ExceptionFallback).GetString(bytes);
                }
            }
            foreach (char c in text)
                if (Char.IsControl(c) && c != '\r' && c != '\n' && c != '\t') throw new InvalidDataException();
            return text;
        }

        private static bool IsWord(XElement element)
        {
            string name = element.Name.NamespaceName;
            return name == "http://schemas.openxmlformats.org/wordprocessingml/2006/main" ||
                name == "http://purl.oclc.org/ooxml/wordprocessingml/main";
        }

        private static bool IsHancom(XElement element)
        {
            string name = element.Name.NamespaceName;
            return name.StartsWith("http://www.hancom.co.kr/hwpml/", StringComparison.Ordinal) &&
                name.EndsWith("/paragraph", StringComparison.Ordinal);
        }

        private static bool IsSpreadsheet(XElement element)
        {
            string name = element.Name.NamespaceName;
            return name == "http://schemas.openxmlformats.org/spreadsheetml/2006/main" ||
                name == "http://purl.oclc.org/ooxml/spreadsheetml/main";
        }

        private static void ReadWord(OfficeArchive archive, TextCapture text)
        {
            XElement root = archive.ReadXml("word/document.xml");
            if (root.Name.LocalName != "document" || !IsWord(root)) throw new InvalidDataException();
            ReadParagraphs(root, IsWord, text);
        }

        private static void ReadHancom(OfficeArchive archive, TextCapture text)
        {
            var sections = archive.Names.Select(path => new { Path = path, Order = HancomSection(path) })
                .Where(section => section.Order >= 0).OrderBy(section => section.Order).ToArray();
            if (sections.Length == 0 || sections.Length > 128 || sections.Select(section => section.Order).Distinct().Count() != sections.Length)
                throw new InvalidDataException();
            foreach (var section in sections)
            {
                XElement root = archive.ReadXml(section.Path);
                if (root.Name.LocalName != "sec" && root.Name.LocalName != "section") throw new InvalidDataException();
                ReadParagraphs(root, IsHancom, text);
                if (text.Full) break;
            }
        }

        private static int HancomSection(string path)
        {
            const string prefix = "Contents/section";
            int number;
            return path.StartsWith(prefix, StringComparison.Ordinal) && path.EndsWith(".xml", StringComparison.Ordinal) &&
                Int32.TryParse(path.Substring(prefix.Length, path.Length - prefix.Length - 4), NumberStyles.None,
                    CultureInfo.InvariantCulture, out number) ? number : -1;
        }

        private static void ReadParagraphs(XElement root, Func<XElement, bool> inNamespace, TextCapture text)
        {
            foreach (XElement element in root.Descendants())
            {
                if (!inNamespace(element)) continue;
                string tag = element.Name.LocalName;
                if (tag == "t") text.Add(element.Value);
                else if (tag == "tab") text.Add("\t");
                else if (tag == "br" || tag == "lineBreak") text.Add("\n");
                else if (tag == "p" && text.HasContent) text.SeparateLines();
                else if (tag == "drawing" || tag == "pict" || tag == "object" || tag == "pic" || tag == "altChunk") text.Partial = true;
                if (text.Full) { text.Partial = true; return; }
            }
        }

        private static void ReadWorkbook(OfficeArchive archive, TextCapture text)
        {
            XElement workbook = archive.ReadXml("xl/workbook.xml");
            if (workbook.Name.LocalName != "workbook" || !IsSpreadsheet(workbook)) throw new InvalidDataException();
            XElement properties = workbook.Elements().FirstOrDefault(element => element.Name.LocalName == "workbookPr" && IsSpreadsheet(element));
            string use1904 = properties == null ? null : (string)properties.Attribute("date1904");
            bool is1904 = use1904 == "1" || use1904 == "true";
            var sheets = workbook.Descendants().Where(element => element.Name.LocalName == "sheet" && IsSpreadsheet(element)).ToArray();
            if (sheets.Length == 0 || sheets.Length > 128) throw new InvalidDataException();
            var targets = WorksheetTargets(archive.ReadXml("xl/_rels/workbook.xml.rels"));
            string[] shared = archive.Has("xl/sharedStrings.xml") ? archive.ReadXml("xl/sharedStrings.xml")
                .Elements().Where(element => element.Name.LocalName == "si" && IsSpreadsheet(element))
                .Select(ReadSpreadsheetText).ToArray() : new string[0];
            int[] formats = archive.Has("xl/styles.xml") ? ReadDateFormats(archive.ReadXml("xl/styles.xml")) : new int[0];

            foreach (XElement sheet in sheets)
            {
                const string relationship = "http://schemas.openxmlformats.org/officeDocument/2006/relationships";
                const string strictRelationship = "http://purl.oclc.org/ooxml/officeDocument/relationships";
                string id = (string)sheet.Attribute(XName.Get("id", relationship)) ?? (string)sheet.Attribute(XName.Get("id", strictRelationship));
                string target;
                if (id == null || !targets.TryGetValue(id, out target) || !archive.Has(target))
                {
                    text.Partial = true;
                    continue;
                }
                XElement worksheet = archive.ReadXml(target);
                if (worksheet.Name.LocalName != "worksheet" || !IsSpreadsheet(worksheet)) throw new InvalidDataException();
                string name = (string)sheet.Attribute("name") ?? "시트";
                bool wroteSheet = false;
                foreach (XElement row in worksheet.Descendants().Where(e => e.Name.LocalName == "row" && IsSpreadsheet(e)))
                {
                    int previousColumn = -1;
                    int previousWrittenColumn = -1;
                    foreach (XElement cell in row.Elements().Where(e => e.Name.LocalName == "c" && IsSpreadsheet(e)))
                    {
                        int column = ColumnIndex((string)cell.Attribute("r"), previousColumn + 1);
                        if (column <= previousColumn) throw new InvalidDataException();
                        previousColumn = column;
                        string value = ReadCell(cell, shared, formats, is1904);
                        if (String.IsNullOrWhiteSpace(value))
                        {
                            if (cell.Elements().Any(e => e.Name.LocalName == "f" && IsSpreadsheet(e)))
                                text.Partial = true;
                            continue;
                        }
                        if (!wroteSheet)
                        {
                            text.SeparateLines();
                            text.Add("[" + name + "]\n");
                            wroteSheet = true;
                        }
                        int separators = previousWrittenColumn < 0 ? column : column - previousWrittenColumn;
                        if (separators != 0) text.Add(new string('\t', Math.Min(separators, TextLimit)));
                        text.Add(value);
                        previousWrittenColumn = column;
                        if (text.Full) { text.Partial = true; return; }
                    }
                    if (previousWrittenColumn >= 0) text.SeparateLines();
                }
                if (worksheet.Descendants().Any(e => (e.Name.LocalName == "drawing" || e.Name.LocalName == "oleObjects") && IsSpreadsheet(e)))
                    text.Partial = true;
            }
        }

        private static Dictionary<string, string> WorksheetTargets(XElement relationships)
        {
            var result = new Dictionary<string, string>(StringComparer.Ordinal);
            foreach (XElement element in relationships.Elements())
            {
                string ns = element.Name.NamespaceName;
                string type = (string)element.Attribute("Type") ?? "";
                if (element.Name.LocalName != "Relationship" ||
                    (ns != "http://schemas.openxmlformats.org/package/2006/relationships" && ns != "http://purl.oclc.org/ooxml/package/relationships") ||
                    !type.EndsWith("/worksheet", StringComparison.Ordinal) ||
                    String.Equals((string)element.Attribute("TargetMode"), "External", StringComparison.OrdinalIgnoreCase)) continue;
                string id = (string)element.Attribute("Id");
                string target = (string)element.Attribute("Target");
                if (String.IsNullOrEmpty(id) || String.IsNullOrEmpty(target) || target.IndexOfAny(new[] { ':', '\\', '%', '?', '#' }) >= 0) continue;
                string path = target[0] == '/' ? target.Substring(1) : "xl/" + target;
                if (!path.StartsWith("xl/worksheets/", StringComparison.Ordinal) || !path.EndsWith(".xml", StringComparison.Ordinal) ||
                    !OfficeArchive.IsSafePath(path)) continue;
                if (result.ContainsKey(id)) throw new InvalidDataException();
                result.Add(id, path);
            }
            return result;
        }

        private static int ColumnIndex(string reference, int fallback)
        {
            if (String.IsNullOrEmpty(reference)) return fallback;
            int value = 0;
            foreach (char letter in reference)
            {
                if (letter < 'A' || letter > 'Z') break;
                value = value * 26 + letter - 'A' + 1;
                if (value > 16384) throw new InvalidDataException();
            }
            if (value == 0) throw new InvalidDataException();
            return value - 1;
        }

        private static string ReadSpreadsheetText(XElement element)
        {
            return String.Concat(element.Descendants().Where(e => e.Name.LocalName == "t" && IsSpreadsheet(e) &&
                !e.Ancestors().Any(ancestor => ancestor.Name.LocalName == "rPh")).Select(e => e.Value));
        }

        private static int[] ReadDateFormats(XElement styles)
        {
            XElement formats = styles.Elements().FirstOrDefault(e => e.Name.LocalName == "cellXfs" && IsSpreadsheet(e));
            if (formats == null) return new int[0];
            return formats.Elements().Where(e => e.Name.LocalName == "xf" && IsSpreadsheet(e)).Select(e =>
            {
                int id;
                return Int32.TryParse((string)e.Attribute("numFmtId"), NumberStyles.None, CultureInfo.InvariantCulture, out id) ? id : 0;
            }).ToArray();
        }

        private static string ReadCell(XElement cell, string[] shared, int[] formats, bool is1904)
        {
            string type = (string)cell.Attribute("t");
            if (type == "inlineStr") return ReadSpreadsheetText(cell);
            XElement node = cell.Elements().FirstOrDefault(e => e.Name.LocalName == "v" && IsSpreadsheet(e));
            if (node == null) return ""; // A formula without a saved value is never evaluated.
            string value = node.Value;
            int index;
            if (type == "s")
            {
                if (!Int32.TryParse(value, NumberStyles.None, CultureInfo.InvariantCulture, out index) || index >= shared.Length)
                    throw new InvalidDataException();
                return shared[index];
            }
            if ((type == null || type == "n") && Int32.TryParse((string)cell.Attribute("s"), NumberStyles.None,
                CultureInfo.InvariantCulture, out index) && index < formats.Length &&
                ((formats[index] >= 14 && formats[index] <= 17) || formats[index] == 22))
            {
                double serial;
                if (Double.TryParse(value, NumberStyles.Float, CultureInfo.InvariantCulture, out serial) && !Double.IsNaN(serial) &&
                    !Double.IsInfinity(serial) && serial >= (is1904 ? 0 : 1) && serial < 2957000 && (is1904 || Math.Floor(serial) != 60))
                {
                    try
                    {
                        DateTime date = is1904 ? new DateTime(1904, 1, 1).AddDays(serial)
                            : new DateTime(1899, 12, 31).AddDays(serial < 60 ? serial : serial - 1);
                        string format = date.TimeOfDay == TimeSpan.Zero ? "yyyy-MM-dd" : "yyyy-MM-dd HH:mm:ss";
                        return date.ToString(format, CultureInfo.InvariantCulture);
                    }
                    catch (ArgumentOutOfRangeException) { }
                }
            }
            return value;
        }

        private sealed class TextCapture
        {
            private readonly StringBuilder value = new StringBuilder();
            internal bool Partial { get; set; }
            internal bool Full { get { return value.Length >= TextLimit; } }
            internal bool HasContent { get { return value.Length != 0; } }

            internal void Add(string text)
            {
                if (String.IsNullOrEmpty(text)) return;
                int length = Math.Min(TextLimit - value.Length, text.Length);
                if (length < text.Length)
                {
                    Partial = true;
                    if (length > 0 && Char.IsHighSurrogate(text[length - 1])) length--;
                }
                value.Append(text, 0, length);
            }

            internal void SeparateLines()
            {
                if (HasContent && value[value.Length - 1] != '\n') Add("\n");
            }

            public override string ToString() { return value.ToString().Trim(); }
        }

        private sealed class OfficeArchive : IDisposable
        {
            private readonly ZipArchive archive;
            private readonly Dictionary<string, ZipArchiveEntry> entries = new Dictionary<string, ZipArchiveEntry>(StringComparer.Ordinal);
            private int readBytes;
            internal IEnumerable<string> Names { get { return entries.Keys; } }

            internal OfficeArchive(byte[] bytes)
            {
                archive = new ZipArchive(new MemoryStream(bytes, false), ZipArchiveMode.Read);
                try
                {
                    if (archive.Entries.Count > MaxEntries) throw new InvalidDataException();
                    var names = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
                    foreach (ZipArchiveEntry entry in archive.Entries)
                    {
                        string name = entry.FullName.TrimEnd('/');
                        if (!IsSafePath(name) || !names.Add(entry.FullName)) throw new InvalidDataException();
                        if (!entry.FullName.EndsWith("/", StringComparison.Ordinal)) entries.Add(name, entry);
                    }
                }
                catch { archive.Dispose(); throw; }
            }

            internal static bool IsSafePath(string path)
            {
                if (String.IsNullOrEmpty(path) || path.Length > 512 || path.IndexOfAny(new[] { '\\', ':' }) >= 0 || path.Any(Char.IsControl))
                    return false;
                return path.Split('/').All(part => part.Length != 0 && part != "." && part != "..");
            }

            internal bool Has(string name) { return entries.ContainsKey(name); }

            internal XElement ReadXml(string name)
            {
                ZipArchiveEntry entry;
                int budget = Math.Min(MaxXmlBytes, MaxXmlTotalBytes - readBytes);
                if (!entries.TryGetValue(name, out entry) || entry.Length <= 0 || entry.Length > budget)
                    throw new InvalidDataException();
                byte[] data;
                using (var source = entry.Open()) data = ReadBounded(source, budget);
                readBytes += data.Length;
                var settings = new XmlReaderSettings
                {
                    DtdProcessing = DtdProcessing.Prohibit, XmlResolver = null,
                    MaxCharactersInDocument = MaxXmlBytes, MaxCharactersFromEntities = 0
                };
                using (var memory = new MemoryStream(data, false))
                using (var reader = XmlReader.Create(memory, settings))
                {
                    while (reader.Read())
                        if (reader.Depth > 80) throw new InvalidDataException();
                }
                using (var memory = new MemoryStream(data, false))
                using (var reader = XmlReader.Create(memory, settings))
                {
                    var document = XDocument.Load(reader, LoadOptions.None);
                    if (document.Root == null) throw new InvalidDataException();
                    return document.Root;
                }
            }

            public void Dispose() { archive.Dispose(); }
        }
    }
}
