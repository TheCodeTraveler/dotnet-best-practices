using DeviceTests.Runners;

namespace MyApp.DeviceTests;

// The entry points that DeviceTests.Runners.SourceGen generates call CreateMauiApp.
public static class MauiProgram
{
#if MACCATALYST
	static Foundation.NSObject? timerPrecisionActivity;
#endif

	// Add what your library needs, for example builder.UseMyLibrary(). The test app and the tests both use it.
	public static MauiAppBuilder ConfigureApp(MauiAppBuilder builder) => builder.UseMyLibrary();

	public static MauiApp CreateMauiApp()
	{
		// A build switch, not a category: on Windows a filtered run first starts the app without the filter, to list the categories.
#if NEVER_STARTS
		Environment.FailFast("This app never starts, on purpose.");
#endif

#if MACCATALYST
		// macOS slows down the timers of an app whose window is covered, and tests that wait then time out.
		timerPrecisionActivity ??= Foundation.NSProcessInfo.ProcessInfo.BeginActivity(
			Foundation.NSActivityOptions.UserInitiated | Foundation.NSActivityOptions.LatencyCritical,
			"Running device tests");
#endif

		return MauiProgramDefaults.CreateMauiApp(
			_ => new TestOptions
			{
				Assemblies = [typeof(MauiProgram).Assembly],
				SkipCategories = typeof(TestCategory).GetHeadlessSkipCategories(TestCategory.RequiresUserInteraction)
			},
			builder => ConfigureApp(builder));
	}
}