using System;
using System.IO;
using System.Text;
using UglyToad.PdfPig;
using UglyToad.PdfPig.DocumentLayoutAnalysis.TextExtractor;

internal static class Program
{
    private const int InputLimit = 20 * 1024 * 1024;
    private const int TextLimit = 7500;
    private const int PageLimit = 30;

    private static int Main()
    {
        Console.OutputEncoding = new UTF8Encoding(false);
        try
        {
            using var input = Console.OpenStandardInput();
            using var buffer = new MemoryStream();
            byte[] chunk = new byte[8192];
            int read;
            while ((read = input.Read(chunk, 0, chunk.Length)) != 0)
            {
                if (buffer.Length + read > InputLimit)
                    return Unprocessed();
                buffer.Write(chunk, 0, read);
            }
            buffer.Position = 0;
            using var pdf = PdfDocument.Open(buffer);
            var text = new StringBuilder();
            bool partial = pdf.NumberOfPages > PageLimit;
            for (int index = 1; index <= Math.Min(pdf.NumberOfPages, PageLimit); index++)
            {
                var page = pdf.GetPage(index);
                string pageText = ContentOrderTextExtractor.GetText(page);
                if (page.NumberOfImages > 0)
                    partial = true;
                if (String.IsNullOrWhiteSpace(pageText))
                    continue;

                if (text.Length > 0 && text.Length < TextLimit)
                    text.Append('\n');
                for (int offset = 0; offset < pageText.Length; offset++)
                {
                    char character = pageText[offset];
                    if (Char.IsControl(character) && character != '\r' && character != '\n' && character != '\t')
                        continue;
                    if (text.Length == TextLimit || (Char.IsHighSurrogate(character) && text.Length == TextLimit - 1))
                    {
                        partial = true;
                        break;
                    }
                    text.Append(character);
                }
                if (text.Length >= TextLimit - 1 && index < pdf.NumberOfPages)
                {
                    partial = true;
                    break;
                }
            }
            if (String.IsNullOrWhiteSpace(text.ToString()))
                return Unprocessed();

            Console.WriteLine(partial ? "PARTIAL" : "EXTRACTED");
            Console.Write(text.ToString());
            return 0;
        }
        catch (Exception)
        {
            return Unprocessed();
        }
    }

    private static int Unprocessed()
    {
        Console.WriteLine("UNPROCESSED");
        return 0;
    }
}
