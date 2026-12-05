using System;
using System.Drawing;
using System.Drawing.Imaging;
using System.IO;
using System.Linq;
using System.Threading;

namespace ScheduleHelperSample
{
    // Explicit diagnostic only. The date appears exclusively inside the synthetic image.
    internal static class SyntheticRegistrationCheck
    {
        internal static int Run()
        {
            string directory = Path.Combine(Path.GetTempPath(), "ScheduleHelper-live-" + Guid.NewGuid().ToString("N"));
            string path = Path.Combine(directory, "probe.sqlite3");
            try
            {
                long id;
                using (var store = new TaskStore(path))
                {
                    id = store.CreateAiRequest("첨부 공문에서 제출 업무와 마감일을 찾아 주세요.", new[] { NoticeImage() });
                    var input = store.ListPendingAiRequests().Single();
                    var proposals = AiTaskClient.AnalyzeAsync(input.Input, store.ReadAiRequestImages(id, input.Revision),
                        CancellationToken.None).GetAwaiter().GetResult();
                    if (!store.SaveAiResponse(id, proposals, input.Revision) || store.List().Count != 0)
                        throw new InvalidOperationException("분석 결과 저장 또는 승인 전 업무 수 검증 실패");
                }
                using (var reopened = new TaskStore(path))
                {
                    var ready = reopened.ListPendingAiRequests().Single();
                    var item = ready.Proposals.Single();
                    if (!ready.IsReady || !item.Title.Contains("점검표") || item.DateStatus != AiDateStatus.Explicit ||
                        item.DueDate != new DateTime(2029, 3, 14))
                        throw new InvalidOperationException("합성 캡처에서 업무명과 명시된 마감일을 확인하지 못했습니다.");
                    if (reopened.ApproveAiRequest(id, new[] { 0 }) != 1 ||
                        reopened.ApproveAiRequest(id, new[] { 0 }) != 0 ||
                        reopened.ListDeadlineDates()[reopened.List().Single().Id] != item.DueDate)
                        throw new InvalidOperationException("승인 및 중복 등록 검증 실패");
                }
                Console.WriteLine("PASS synthetic image to approved SQLite task via subscription CLI");
                return 0;
            }
            catch (SubscriptionRequiredException error)
            {
                Console.Error.WriteLine(error.Message);
                return 3;
            }
            catch (Exception error)
            {
                Console.Error.WriteLine(error.Message);
                return 1;
            }
            finally
            {
                if (Directory.Exists(directory))
                    Directory.Delete(directory, true);
            }
        }

        private static AiAnalysisImage NoticeImage()
        {
            using (var bitmap = new Bitmap(1050, 230))
            using (var graphics = Graphics.FromImage(bitmap))
            using (var font = new Font("Malgun Gothic", 23))
            using (var stream = new MemoryStream())
            {
                graphics.Clear(Color.White);
                graphics.DrawString("합성 공문   시설 점검표 제출 요청", font, Brushes.Black, 20, 18);
                graphics.DrawString("제출 항목   시설 점검표", font, Brushes.Black, 20, 85);
                graphics.DrawString("제출 기한   2029년 3월 14일까지", font, Brushes.Black, 20, 152);
                bitmap.Save(stream, ImageFormat.Png);
                return new AiAnalysisImage("image/png", stream.ToArray());
            }
        }
    }
}
