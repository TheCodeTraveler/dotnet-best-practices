namespace MyApp.DeviceTests;

// Each test class has one of these: [Category(TestCategory.Example)]. Name them after features, so that a run can test one feature.
public static class TestCategory
{
	public const string Example = nameof(Example);

	// Only for tests that need a person. The scripts and CI never run them.
	public const string RequiresUserInteraction = nameof(RequiresUserInteraction);
}
