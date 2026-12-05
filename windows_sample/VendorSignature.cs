using System;
using System.Runtime.InteropServices;
using System.Security.Cryptography.X509Certificates;

namespace ScheduleHelperSample
{
    internal static class VendorSignature
    {
        // Trust is established by Windows Authenticode before inspecting the publisher name.
        internal static bool IsAnthropic(string path)
        {
            return IsPublisher(path,"Anthropic, PBC");
        }

        internal static bool IsOpenAI(string path)
        {
            return IsPublisher(path,"OpenAI OpCo, LLC");
        }

        private static bool IsPublisher(string path,string publisher)
        {
            var file=new FileInfo { Size=(uint)Marshal.SizeOf(typeof(FileInfo)), Path=path };
            IntPtr ptr=Marshal.AllocHGlobal((int)file.Size);
            try
            {
                Marshal.StructureToPtr(file,ptr,false);
                var verify=new TrustData { Size=(uint)Marshal.SizeOf(typeof(TrustData)), UI=2, Choice=1, File=ptr, StateAction=1 };
                Guid action=new Guid("00AAC56B-CD44-11d0-8CC2-00C04FC295EE");
                try
                {
                    if(WinVerifyTrust(new IntPtr(-1),ref action,ref verify)!=0)return false;
                    using(var cert=new X509Certificate2(X509Certificate.CreateFromSignedFile(path)))
                        return String.Equals(cert.GetNameInfo(X509NameType.SimpleName,false),publisher,StringComparison.Ordinal);
                }
                finally {verify.StateAction=2;WinVerifyTrust(new IntPtr(-1),ref action,ref verify);}
            }
            finally {Marshal.DestroyStructure(ptr,typeof(FileInfo));Marshal.FreeHGlobal(ptr);}
        }
        [StructLayout(LayoutKind.Sequential,CharSet=CharSet.Unicode)]
        private struct FileInfo {internal uint Size;[MarshalAs(UnmanagedType.LPWStr)]internal string Path;internal IntPtr Handle,KnownSubject;}
        [StructLayout(LayoutKind.Sequential)]
        private struct TrustData
        {
            internal uint Size;internal IntPtr Policy,Sip;internal uint UI,Revocation,Choice;
            internal IntPtr File;internal uint StateAction;internal IntPtr State,Url;internal uint Flags,Context;
            internal IntPtr SignatureSettings;
        }
        [DllImport("wintrust.dll",ExactSpelling=true)]
        private static extern int WinVerifyTrust(IntPtr hwnd,ref Guid action,ref TrustData data);
    }
}
