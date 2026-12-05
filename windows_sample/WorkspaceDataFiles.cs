using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Text;
using System.Text.RegularExpressions;
using System.Xml;

namespace ScheduleHelperSample
{
    internal static class WorkspaceDataFiles
    {
        private static readonly UTF8Encoding Utf8Bom = new UTF8Encoding(true);
        private static readonly UTF8Encoding Utf8WithoutBom = new UTF8Encoding(false);
        private const string SpreadsheetNs = "http://schemas.openxmlformats.org/spreadsheetml/2006/main";
        private const string OfficeRels = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/";
        private const string PackageRels = "http://schemas.openxmlformats.org/package/2006/relationships";
        private static readonly string[] AnnualHeader = { "업무명", "관측일", "구분", "기준 학사일정" };
        private static readonly string[] AcademicHeader = { "일정명", "날짜" };
        private static readonly Regex ExcelEscape = new Regex(@"_[xX][0-9A-Fa-f]{4}_", RegexOptions.CultureInvariant);

        internal static string TemplateTsv(bool academic)
        {
            return String.Join("\t", academic ? AcademicHeader : AnnualHeader) + "\r\n";
        }

        internal static void WriteTemplate(string path, bool academic)
        {
            WriteAtomically(path, stream =>
            {
                using (var writer = new StreamWriter(stream, Utf8Bom, 4096, true))
                    writer.Write(TemplateTsv(academic));
            });
        }

        internal static IReadOnlyList<string[]> ParseTsv(string text, bool academic)
        {
            var result = new List<string[]>();
            if (String.IsNullOrWhiteSpace(text))
                return result;
            if (text.Length > 4 * 1024 * 1024 || Encoding.UTF8.GetByteCount(text) > 4 * 1024 * 1024 ||
                text.IndexOf('\0') >= 0)
                throw new FormatException("업무 표준 양식은 4MiB 이하의 텍스트를 사용하세요.");

            string[] header = academic ? AcademicHeader : AnnualHeader;
            var field = new StringBuilder();
            var fields = new List<string>();
            bool quoted = false;
            bool afterQuote = false;
            for (int i = text[0] == '\uFEFF' ? 1 : 0; i <= text.Length; i++)
            {
                bool end = i == text.Length;
                char c = end ? '\n' : text[i];
                if (quoted)
                {
                    if (end)
                        throw new FormatException("따옴표로 묶은 항목이 닫히지 않았습니다.");
                    if (c == '"' && i + 1 < text.Length && text[i + 1] == '"')
                    {
                        field.Append('"');
                        i++;
                    }
                    else if (c == '"')
                    {
                        quoted = false;
                        afterQuote = true;
                    }
                    else
                        field.Append(c);
                    continue;
                }

                if (c != '\t' && c != '\r' && c != '\n')
                {
                    if (afterQuote)
                        throw new FormatException("닫는 따옴표 뒤에는 탭 또는 새 줄을 사용하세요.");
                    if (c == '"' && field.Length == 0)
                        quoted = true;
                    else
                        field.Append(c);
                    continue;
                }

                fields.Add(field.ToString());
                field.Clear();
                afterQuote = false;
                if (c == '\t')
                    continue;
                if (c == '\r' && i + 1 < text.Length && text[i + 1] == '\n')
                    i++;
                if (fields.Any(value => !String.IsNullOrWhiteSpace(value)))
                {
                    if (fields.Count != header.Length)
                        throw new FormatException("표준 양식의 열 수를 확인하세요.");
                    var row = fields.ToArray();
                    if (result.Count != 0 || !row.SequenceEqual(header))
                        result.Add(row);
                }
                fields.Clear();
            }
            return result;
        }

        internal static void ExportTasks(string path, IEnumerable<string[]> rows)
        {
            string extension = Path.GetExtension(path).ToLowerInvariant();
            switch (extension)
            {
                case ".csv": WriteAtomically(path, stream => WriteCsv(stream, rows)); break;
                case ".xlsx": WriteAtomically(path, stream => WriteXlsx(stream, rows)); break;
                default: throw new ArgumentException("CSV 또는 XLSX 파일 확장자를 사용하세요.");
            }
        }

        private static void WriteCsv(Stream stream, IEnumerable<string[]> rows)
        {
            using (var writer = new StreamWriter(stream, Utf8Bom, 4096, true))
            {
                writer.NewLine = "\r\n";
                foreach (string[] row in rows)
                    writer.WriteLine(String.Join(",", row.Select(value =>
                    {
                        string safe = NeutralizeFormula(value ?? "");
                        return "\"" + safe.Replace("\"", "\"\"") + "\"";
                    })));
            }
        }

        private static string NeutralizeFormula(string value)
        {
            int index = 0;
            while (index < value.Length && (Char.IsWhiteSpace(value[index]) || Char.IsControl(value[index]) ||
                Char.GetUnicodeCategory(value[index]) == UnicodeCategory.Format))
                index++;
            bool control = index > 0 && (value[0] == '\t' || value[0] == '\r' || value[0] == '\n');
            const string formulaPrefixes = "=+-@＝＋－＠";
            return control || (index < value.Length && formulaPrefixes.IndexOf(value[index]) >= 0) ? "'" + value : value;
        }

        private static void WriteXlsx(Stream stream, IEnumerable<string[]> rows)
        {
            using (var archive = new ZipArchive(stream, ZipArchiveMode.Create, true))
            {
                const string contentBase = "application/vnd.openxmlformats-officedocument.spreadsheetml.";
                WriteZipText(archive, "[Content_Types].xml",
                    "<Types xmlns=\"http://schemas.openxmlformats.org/package/2006/content-types\">" +
                    "<Default Extension=\"rels\" ContentType=\"application/vnd.openxmlformats-package.relationships+xml\"/>" +
                    "<Default Extension=\"xml\" ContentType=\"application/xml\"/>" +
                    "<Override PartName=\"/xl/workbook.xml\" ContentType=\"" + contentBase + "sheet.main+xml\"/>" +
                    "<Override PartName=\"/xl/worksheets/sheet1.xml\" ContentType=\"" + contentBase + "worksheet+xml\"/></Types>");
                WriteZipText(archive, "_rels/.rels",
                    "<Relationships xmlns=\"" + PackageRels + "\"><Relationship Id=\"rId1\" Type=\"" +
                    OfficeRels + "officeDocument\" Target=\"xl/workbook.xml\"/></Relationships>");
                WriteZipText(archive, "xl/workbook.xml",
                    "<workbook xmlns=\"" + SpreadsheetNs + "\" xmlns:r=\"" + OfficeRels.TrimEnd('/') +
                    "\"><sheets><sheet name=\"업무\" sheetId=\"1\" r:id=\"rId1\"/></sheets></workbook>");
                WriteZipText(archive, "xl/_rels/workbook.xml.rels",
                    "<Relationships xmlns=\"" + PackageRels + "\"><Relationship Id=\"rId1\" Type=\"" +
                    OfficeRels + "worksheet\" Target=\"worksheets/sheet1.xml\"/></Relationships>");
                using (Stream sheet = archive.CreateEntry("xl/worksheets/sheet1.xml", CompressionLevel.Optimal).Open())
                using (XmlWriter writer = XmlWriter.Create(sheet, new XmlWriterSettings
                    { Encoding = Utf8WithoutBom, NewLineHandling = NewLineHandling.Entitize }))
                {
                    writer.WriteStartElement("worksheet", SpreadsheetNs);
                    writer.WriteStartElement("sheetData", SpreadsheetNs);
                    int rowIndex = 0;
                    foreach (string[] row in rows)
                    {
                        if (++rowIndex > 1048576)
                            throw new IOException("Excel 시트의 최대 행 수를 초과했습니다. 기간을 좁혀 다시 내보내세요.");
                        writer.WriteStartElement("row", SpreadsheetNs);
                        writer.WriteAttributeString("r", rowIndex.ToString(CultureInfo.InvariantCulture));
                        for (int column = 0; column < row.Length; column++)
                        {
                            string value = row[column] ?? "";
                            if (value.Length > 32767)
                                throw new IOException("Excel 셀 한도인 32,767자를 넘는 항목이 있습니다. CSV로 내보내세요.");
                            writer.WriteStartElement("c", SpreadsheetNs);
                            writer.WriteAttributeString("r", ColumnName(column) + rowIndex.ToString(CultureInfo.InvariantCulture));
                            writer.WriteAttributeString("t", "inlineStr");
                            writer.WriteStartElement("is", SpreadsheetNs);
                            writer.WriteStartElement("t", SpreadsheetNs);
                            writer.WriteAttributeString("xml", "space", "http://www.w3.org/XML/1998/namespace", "preserve");
                            writer.WriteString(EncodeSpreadsheetText(value));
                            writer.WriteEndElement();
                            writer.WriteEndElement();
                            writer.WriteEndElement();
                        }
                        writer.WriteEndElement();
                    }
                    writer.WriteEndElement();
                    writer.WriteEndElement();
                }
            }
        }

        private static string ColumnName(int column)
        {
            var name = new StringBuilder();
            for (int number = column + 1; number > 0; number = (number - 1) / 26)
                name.Insert(0, (char)('A' + (number - 1) % 26));
            return name.ToString();
        }

        private static string EncodeSpreadsheetText(string value)
        {
            value = ExcelEscape.Replace(value, match => "_x005F_" + match.Value.Substring(1));
            var result = new StringBuilder(value.Length);
            for (int i = 0; i < value.Length; i++)
            {
                char c = value[i];
                if (Char.IsHighSurrogate(c) && i + 1 < value.Length && Char.IsLowSurrogate(value[i + 1]))
                    result.Append(c).Append(value[++i]);
                else if (XmlConvert.IsXmlChar(c))
                    result.Append(c);
                else
                    result.Append("_x").Append(((int)c).ToString("X4", CultureInfo.InvariantCulture)).Append('_');
            }
            return result.ToString();
        }

        private static void WriteZipText(ZipArchive archive, string name, string data)
        {
            using (var writer = new StreamWriter(archive.CreateEntry(name).Open(), Utf8WithoutBom))
                writer.Write(data);
        }

        private static void WriteAtomically(string path, Action<Stream> write)
        {
            string destination = Path.GetFullPath(path);
            string temporary = Path.Combine(Path.GetDirectoryName(destination), ".schedule-export-" + Guid.NewGuid().ToString("N"));
            try
            {
                using (var stream = new FileStream(temporary, FileMode.CreateNew, FileAccess.Write, FileShare.None))
                    write(stream);
                if (File.Exists(destination))
                    File.Replace(temporary, destination, null);
                else
                    File.Move(temporary, destination);
            }
            finally
            {
                File.Delete(temporary);
            }
        }
    }
}
