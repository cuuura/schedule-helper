using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Web.Script.Serialization;
using ScheduleHelperSample;

internal static class AiContractSmoke
{
    private static readonly DateTime ExplicitDate = new DateTime(2028, 2, 29);
    private static readonly DateTime InferredDate = new DateTime(2028, 3, 1);
    private const string ExplicitProposal = "{\"title\":\"시설 점검표 제출\",\"due_date\":\"2028-02-29\"," +
        "\"date_status\":\"explicit\",\"date_evidence\":\"2028년 2월 29일까지\"}";
    private const string InferredProposal = "{\"title\":\"자체 점검\",\"due_date\":\"2028-03-01\"," +
        "\"date_status\":\"inferred\",\"date_evidence\":\"다음 날 자체 점검\"}";

    private static int Main(string[] args)
    {
        string directory = Path.Combine(args[0], "ai-contract-" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(directory);
        string database = Path.Combine(directory, "capture.sqlite3");
        try
        {
            VerifyRegistration(database, VerifyContract());
            Console.WriteLine("PASS AI response contract, durable proposals, date confirmation and approval retry");
            return 0;
        }
        finally
        {
            Directory.Delete(directory, true);
        }
    }

    private static AiTaskProposal[] VerifyContract()
    {
        var proposals = AiTaskClient.ParseTitles(Response(ExplicitProposal + "," + InferredProposal));
        RejectResponse(ExplicitProposal.Replace("\"title\":", "\"action\":\"complete_task\",\"title\":"),
            "an extra action in a proposal");
        RejectResponse(ExplicitProposal.Replace("\"title\":", "\"tit\\u006ce\":\"다른 제목\",\"title\":"),
            "a duplicate field name spelled with a Unicode escape");
        RejectResponse(ExplicitProposal.Replace("2028-02-29", "2027-02-29"), "an impossible date");
        RejectResponse(ExplicitProposal.Replace("2028-02-29", "2028-02-29T10:00:00Z"),
            "a timestamp instead of a date");
        RejectResponse(ExplicitProposal.Replace("\"explicit\"", "\"unreadable\""), "a date invented for unreadable input");
        return proposals;
    }

    private static string Response(string proposals)
    {
        return "{\"type\":\"result\",\"subtype\":\"success\",\"is_error\":false,\"permission_denials\":[]," +
            "\"result\":" + new JavaScriptSerializer().Serialize("{\"tasks\":[" + proposals + "]}") + "}";
    }

    private static void RejectResponse(string proposal, string reason)
    {
        try
        {
            AiTaskClient.ParseTitles(Response(proposal));
        }
        catch (FormatException)
        {
            return;
        }
        throw new InvalidOperationException("The parser accepted " + reason);
    }

    private static void VerifyRegistration(string database, AiTaskProposal[] proposals)
    {
        Require(proposals.Length == 2 && proposals[0].DateStatus == AiDateStatus.Explicit &&
            proposals[0].DueDate == ExplicitDate && proposals[0].DateEvidence == "2028년 2월 29일까지" &&
            proposals[1].DateStatus == AiDateStatus.Inferred && proposals[1].DueDate == InferredDate,
            "The parser must retain the dates, evidence and distinct certainty levels");

        long requestId;
        using (var store = new TaskStore(database))
        {
            requestId = store.CreateAiRequest("제출 기한 2028년 2월 29일까지. 다음 날 자체 점검.");
            var original = store.ListPendingAiRequests().Single();
            Require(store.SaveAiResponse(requestId, proposals, original.Revision) && store.List().Count == 0,
                "Saving validated proposals must preserve the original without adding tasks");
        }

        using (var store = new TaskStore(database))
        {
            var ready = store.ListPendingAiRequests().Single();
            Require(ready.IsReady && ready.Proposals[0].DueDate == ExplicitDate &&
                ready.Proposals[1].DateStatus == AiDateStatus.Inferred,
                "Parsed dates and certainty must survive reopening without another response");
            Require(store.ApproveAiRequest(requestId, new[] { 0 }) == 1 &&
                store.ApproveAiRequest(requestId, new[] { 0 }) == 0,
                "The same explicit proposal must apply only once");
            Require(store.ListPendingAiRequests().Single().Proposals[0].IsApproved,
                "The approved position must remain identifiable while a decision is outstanding");

            try
            {
                store.ApproveAiRequest(requestId, new[] { 1 });
                throw new InvalidOperationException("An inferred date requires a user decision");
            }
            catch (ArgumentException)
            {
                Require(store.List().Count == 1, "Failed date confirmation must leave the saved proposals and tasks intact");
            }
        }

        using (var store = new TaskStore(database))
        {
            Require(store.ApproveAiRequest(requestId, new[] { 0 }) == 0,
                "Retrying after reopening must skip the persisted approval");
            Require(store.ApproveAiRequest(requestId, new[] { 1 },
                new Dictionary<int, DateTime?> { { 1, InferredDate } }) == 1 &&
                store.ApproveAiRequest(requestId, new[] { 0, 1 }) == 0 &&
                store.ListPendingAiRequests().Count == 0,
                "Confirming the remaining proposal must complete the request exactly once");

            var tasks = store.List();
            var deadlines = store.ListDeadlineDates();
            Require(tasks.Count == 2 && deadlines[tasks[0].Id] == ExplicitDate && deadlines[tasks[1].Id] == InferredDate,
                "Approved dates must be stored as separate civil deadlines");
        }
    }

    private static void Require(bool condition, string failure)
    {
        if (!condition)
            throw new InvalidOperationException(failure);
    }
}
