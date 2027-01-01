namespace MyApp.DeviceTests;

public partial class GoodTests
{
	static string? GetPlatformText(Badge badge) => ((Android.Widget.TextView)badge.Handler!.PlatformView!).Text;
}
