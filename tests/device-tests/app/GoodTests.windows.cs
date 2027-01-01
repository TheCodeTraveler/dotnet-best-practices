namespace MyApp.DeviceTests;

public partial class GoodTests
{
	static string? GetPlatformText(Badge badge) => ((Microsoft.UI.Xaml.Controls.TextBlock)badge.Handler!.PlatformView!).Text;
}
