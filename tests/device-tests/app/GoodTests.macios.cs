namespace MyApp.DeviceTests;

public partial class GoodTests
{
	static string? GetPlatformText(Badge badge) => ((UIKit.UILabel)badge.Handler!.PlatformView!).Text;
}
