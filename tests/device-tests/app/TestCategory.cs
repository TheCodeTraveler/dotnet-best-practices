namespace MyApp.DeviceTests;

public static class TestCategory
{
	public const string Categories = nameof(Categories);
	public const string Good = nameof(Good);
	public const string Failing = nameof(Failing);
	public const string Crash = nameof(Crash);
	public const string UiThreadException = nameof(UiThreadException);
	public const string Hang = nameof(Hang);
	public const string UiThreadHang = nameof(UiThreadHang);

	// No test has it: a run of it finds nothing to run.
	public const string Empty = nameof(Empty);
	public const string RequiresUserInteraction = nameof(RequiresUserInteraction);
}