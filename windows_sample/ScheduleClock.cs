using System;

namespace ScheduleHelperSample
{
    internal static class ScheduleClock
    {
        internal static readonly TimeZoneInfo Zone = KoreaZone();
        internal static DateTime Now { get { return DateTime.UtcNow.ToKoreanTime(); } }
        internal static DateTime Today { get { return Now.Date; } }
        internal static DateTime ToKoreanTime(this DateTime utc)
        {
            return TimeZoneInfo.ConvertTimeFromUtc(utc.ToUniversalTime(), Zone);
        }
        internal static DateTime ToKoreanUtc(this DateTime wallTime)
        {
            return TimeZoneInfo.ConvertTimeToUtc(DateTime.SpecifyKind(wallTime,DateTimeKind.Unspecified), Zone);
        }
        private static TimeZoneInfo KoreaZone()
        {
            try { return TimeZoneInfo.FindSystemTimeZoneById("Korea Standard Time"); }
            catch(TimeZoneNotFoundException){ return TimeZoneInfo.FindSystemTimeZoneById("Asia/Seoul"); }
        }
    }
}
