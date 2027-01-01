namespace MyLibrary;

/// <summary>A label that shows a count.</summary>
public partial class Badge : Label
{
	/// <summary>Bindable property for <see cref="Count"/>.</summary>
	public static readonly BindableProperty CountProperty = BindableProperty.Create(nameof(Count), typeof(int), typeof(Badge), 0,
		propertyChanged: static (bindable, _, newValue) => ((Badge)bindable).Text = GetText((int)newValue));

	/// <summary>Creates a badge that shows 0.</summary>
	public Badge() => Text = GetText(0);

	/// <summary>The number to show. Above 99 the badge shows 99+.</summary>
	public int Count
	{
		get => (int)GetValue(CountProperty);
		set => SetValue(CountProperty, value);
	}

	static string GetText(int count) => count > 99 ? "99+" : count.ToString(System.Globalization.CultureInfo.CurrentCulture);
}

/// <summary>Adds the library to an app.</summary>
public static class AppBuilderExtensions
{
	/// <summary>Adds the library to an app.</summary>
	public static MauiAppBuilder UseMyLibrary(this MauiAppBuilder builder) => builder;
}
