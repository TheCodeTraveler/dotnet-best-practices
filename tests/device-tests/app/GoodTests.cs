using System.Reflection;

namespace MyApp.DeviceTests;

// tests/device-tests.ps1 expects 10 results here: 8 passed and 2 skipped. Change its numbers with these tests.
[Category(TestCategory.Good)]
[Collection(TestCollections.DisableParallelization)]
public partial class GoodTests : AppTestBase
{
	[Fact]
	public void Passes()
	{
		// Act & Assert
		Assert.True(true);
	}

	[Fact]
	public async Task PassesAsync()
	{
		// Act
		await Task.Delay(50);

		// Assert
		Assert.True(true);
	}

	[Fact(Skip = "skipped when it was built")]
	public void SkippedByTheAttribute()
	{
		// Act & Assert
		Assert.Fail("A skipped test ran.");
	}

	[Fact]
	public void SkippedAtRunTime()
	{
		// Act & Assert
		Skip.If(true, "skipped when it ran");
	}

	[Theory]
	[InlineData(0, "0")]
	[InlineData(100, "99+")]
	public async Task TextFollowsTheCount(int count, string expected)
	{
		// Arrange
		var badge = new Badge();
		await CreateHandlerAsync(badge);

		// Act
		var platformText = await InvokeOnMainThreadAsync(() =>
		{
			badge.Count = count;
			return GetPlatformText(badge);
		});

		// Assert
		Assert.Equal(expected, platformText);
	}

	[Fact]
	public async Task RunsOnTheUiThread()
	{
		// Act
		var isMainThread = await InvokeOnMainThreadAsync(() => MainThread.IsMainThread);

		// Assert
		Assert.True(isMainThread);
	}

	[Fact]
	public async Task BadgeInTheWindow_ShowsItsCount()
	{
		// Arrange
		var badge = new Badge { Count = 3 };
		string? platformText = null;

		// Act
		await AttachAndRun(badge, async _ =>
		{
			await badge.OnLoadedAsync();
			platformText = GetPlatformText(badge);
		});

		// Assert
		Assert.Equal("3", platformText);
	}

	[Fact]
	public void AttributesAreTheSharedOnes()
	{
		// Act
		var assemblyName = typeof(FactAttribute).Assembly.GetName().Name;

		// Assert
		Assert.Equal("DeviceTests.Shared", assemblyName);
	}

	[Fact]
	public void EveryTestHasOneCategory()
	{
		// Act
		var violations = typeof(TestCategory).GetCategoryRuleViolations(Assembly.GetExecutingAssembly(), TestCategory.RequiresUserInteraction);

		// Assert
		Assert.Empty(violations);
	}
}
