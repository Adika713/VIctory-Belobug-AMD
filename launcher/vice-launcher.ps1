$ErrorActionPreference = 'Stop'

Add-Type -AssemblyName PresentationFramework
Add-Type -AssemblyName PresentationCore
Add-Type -AssemblyName System.Xaml
Add-Type -AssemblyName WindowsBase

$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$RepoRoot = Split-Path -Parent $Root
$DriveRoot = [System.IO.Path]::GetPathRoot($RepoRoot)
$Documents = [Environment]::GetFolderPath('MyDocuments')
$ConfigPath = Join-Path $Root 'launcher-config.json'
$LogDir = Join-Path $Root 'logs'

$DefaultRuntime = Join-Path $RepoRoot '_agent_tmp\target-belobug-rx9070xt-diag\debug\victory.exe'
$DefaultGame = Join-Path $DriveRoot 'retailgame\game_scarlett_master.exe'
$DataDir = Join-Path $DriveRoot 'victory-data-retail'
$CacheDir = Join-Path $DriveRoot 'victory-cache-retail'
$SaveTarget = Join-Path $DataDir '7952987A\saves\0009000000000001\00000000-0000-0000-0000-00007952987a'

$UmbraRepoPage = 'https://github.com/Alazuriel/UMBRA/tree/blackshift'
$UmbraRepoUrl = 'https://github.com/Alazuriel/UMBRA.git'
$UmbraBranch = 'blackshift'
$UmbraDir = Join-Path $DriveRoot 'UMBRA-blackshift'
$UmbraExe = Join-Path $UmbraDir 'target\diag\victory.exe'

$SaveSources = @{
    'CHAPTER 1 - Boat Scene'      = Join-Path $Documents 'CHAPTER 1 - Boat Scene\SARC0000~f3a9b4e1a0576c96'
    "CHAPTER 1 - Jason's House"   = Join-Path $Documents "CHAPTER 1 - Jason's House\SARC0001~f3a9b5e1a0576e49"
    '7952987A - 70 percent'       = Join-Path $Documents '7952987A - 70 percent\7952987A'
}

function Get-LauncherConfig {
    if (-not (Test-Path -LiteralPath $ConfigPath)) { return [pscustomobject]@{} }
    try { return (Get-Content -LiteralPath $ConfigPath -Raw | ConvertFrom-Json) }
    catch { return [pscustomobject]@{} }
}

function Save-LauncherConfig {
    param(
        [string]$Runtime, [string]$Game, [string]$Profile, [string]$ConsoleMode,
        [string]$Resolution, [string]$SaveSlot, [string]$TargetFps, [string]$Framegen,
        [string]$RayTracing, [string]$Priority, [string]$SessionLength, [bool]$Preload
    )

    [ordered]@{
        runtime       = $Runtime
        game          = $Game
        profile       = $Profile
        console       = $ConsoleMode
        resolution    = $Resolution
        save_slot     = $SaveSlot
        target_fps    = $TargetFps
        framegen      = $Framegen
        raytracing    = $RayTracing
        priority      = $Priority
        session_length = $SessionLength
        preload       = $Preload
    } | ConvertTo-Json | Set-Content -LiteralPath $ConfigPath -Encoding UTF8
}

function Get-LaunchEnvironment {
    param(
        [string]$Game, [string]$ConsoleMode, [string]$Resolution, [string]$Profile,
        [string]$TargetFps, [string]$RayTracing, [string]$Priority
    )

    $envMap = @{
        VICTORY_GAME_DIR         = Split-Path -Parent $Game
        VICTORY_CACHE_DIR        = $CacheDir
        VICTORY_DATA_DIR         = $DataDir
        VICTORY_TEXTURE_NO_WAIT  = '1'
        VICTORY_RELAY            = '2'
        VICTORY_WIDE_BACK        = '1'
        VICTORY_CARD_REHASH_RUNS = '1'
        VICTORY_JOIN_COPIES      = '1'
        VICTORY_INDIRECT_WINDOW  = '1'
        VICTORY_RELAY_COPY       = '1'
        VICTORY_CARD_STEPS       = '2'
        VICTORY_INDIRECT_BATCH   = '2'
        VICTORY_MAP_THREADS      = '1'
        VICTORY_TITLE_PRIORITIES = '0'
        VICTORY_CARD_AWAKE       = '1'
        VICTORY_SHOW_AFTER       = '1'
        VICTORY_AMBIENT          = '0.8'
        VICTORY_D3D12_DRED       = 'light'
        VICTORY_SKIP_PIPELINES   = 'none'
        VICTORY_UNDER_WIDE       = '0'
        VICTORY_LAND_ECHO        = '0'
        VICTORY_MEMORY_LOG_SECS  = '2'
        VICTORY_LAZY_PHYSICAL    = '1'
        VICTORY_FILE_PHYSICAL    = '1'
        VICTORY_TEXTURE_MAX      = '128'
        VICTORY_DISPLAY_MODE     = $Resolution
        VICTORY_WINDOW_BUDGET_MB = '64'
        VICTORY_RAY_TRACING      = $(if ($RayTracing -eq 'Yes') { '1' } else { '0' })
        VICTORY_LOG              = 'info'
    }

    if ($TargetFps -ne 'Off') {
        $interval = 1000.0 / [double]$TargetFps
        $envMap['VICTORY_TITLE_FPS'] = [string]$TargetFps
        $envMap['VICTORY_FRAME_INTERVAL_MS'] = $interval.ToString('0.###', [System.Globalization.CultureInfo]::InvariantCulture)
    }

    switch ($Priority) {
        'FPS focus' {
            $envMap['VICTORY_TEXTURE_MAX'] = '96'
            $envMap['VICTORY_WINDOW_BUDGET_MB'] = '48'
            $envMap['VICTORY_PIPELINE_WORKERS'] = '16'
        }
        'Graphics focus' {
            $envMap['VICTORY_TEXTURE_MAX'] = '256'
            $envMap['VICTORY_WINDOW_BUDGET_MB'] = '128'
        }
    }

    switch ($Profile) {
        'Shader Boost' {
            $envMap['VICTORY_PIPELINE_WORKERS'] = '16'
        }
        'AMD Tuned' {
            $envMap['VICTORY_PIPELINE_WORKERS'] = '16'
            $envMap['VICTORY_TEXTURE_MAX'] = '192'
            $envMap['VICTORY_WINDOW_BUDGET_MB'] = '96'
        }
        'Texture Boost' {
            $envMap['VICTORY_TEXTURE_LOOK_MS'] = '1000'
        }
        'Diagnostics' {
            $envMap['VICTORY_D3D12_DRED'] = 'full'
            $envMap['VICTORY_MEMORY_LOG_SECS'] = '1'
            $envMap['VICTORY_LOG'] = 'victory_gpu::frame=debug,victory::memory=info,victory_hle::modules::xmem=info,info'
        }
    }

    return $envMap
}

function Get-ForkLabel {
    param([string]$Path)
    if ($Path -match '\\_agent_tmp\\target-([^\\]+)\\(?:debug|diag)\\[^\\]+\.exe$') { return "fork / $($matches[1])" }
    if ($Path -match '\\_agent_tmp\\([^\\]+)\\target\\[^\\]+\\[^\\]+\.exe$') { return "fork / $($matches[1])" }
    if ($Path -match '\\target\\([^\\]+)\\[^\\]+\.exe$') { return "root / $($matches[1])" }
    $parent = Split-Path -Parent $Path
    return Split-Path -Leaf $parent
}

function Get-ForkPaths {
    $found = @()
    $roots = @($RepoRoot, $Documents, $UmbraDir)
    foreach ($root in $roots) {
        if (-not (Test-Path -LiteralPath $root)) { continue }
        $found += Get-ChildItem -LiteralPath $root -Recurse -Depth 6 -Filter victory.exe -File -ErrorAction SilentlyContinue |
            Where-Object { $_.FullName -notmatch '\\deps\\' } |
            Select-Object -ExpandProperty FullName
    }
    return (@($found) | Sort-Object -Unique)
}

$xaml = @'
<Window xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation"
        xmlns:x="http://schemas.microsoft.com/winfx/2006/xaml"
        x:Name="RootWindow"
        Title="NEON COAST // RUNTIME"
        Width="1280" Height="820"
        ResizeMode="NoResize"
        WindowStyle="None"
        AllowsTransparency="True"
        Background="Transparent">

    <Window.Resources>
        <LinearGradientBrush x:Key="NightBrush" StartPoint="0,0" EndPoint="1,1">
            <GradientStop Color="#FF090516" Offset="0"/>
            <GradientStop Color="#FF181033" Offset="0.5"/>
            <GradientStop Color="#FF040812" Offset="1"/>
        </LinearGradientBrush>
        <LinearGradientBrush x:Key="SunBrush" StartPoint="0,0" EndPoint="0,1">
            <GradientStop Color="#FFFFE07A" Offset="0"/>
            <GradientStop Color="#FFFF5E8A" Offset="0.56"/>
            <GradientStop Color="#FFA93CFF" Offset="1"/>
        </LinearGradientBrush>
        <LinearGradientBrush x:Key="PanelBrush" StartPoint="0,0" EndPoint="1,1">
            <GradientStop Color="#D9101026" Offset="0"/>
            <GradientStop Color="#EE060912" Offset="1"/>
        </LinearGradientBrush>
        <LinearGradientBrush x:Key="LaunchBrush" StartPoint="0,0" EndPoint="1,0">
            <GradientStop Color="#FF10E6CE" Offset="0"/>
            <GradientStop Color="#FFFF43B5" Offset="1"/>
        </LinearGradientBrush>
        <SolidColorBrush x:Key="Cyan" Color="#FF31F2DC"/>
        <SolidColorBrush x:Key="Pink" Color="#FFFF5BB8"/>
        <SolidColorBrush x:Key="Muted" Color="#FF9DA9C7"/>

        <Style TargetType="TextBlock">
            <Setter Property="FontFamily" Value="Bahnschrift, Segoe UI"/>
            <Setter Property="Foreground" Value="#FFEAF1FF"/>
        </Style>

        <Style TargetType="TextBox">
            <Setter Property="FontFamily" Value="Consolas"/>
            <Setter Property="FontSize" Value="12"/>
            <Setter Property="Foreground" Value="#FFF2F7FF"/>
            <Setter Property="Background" Value="#FF0B1024"/>
            <Setter Property="BorderBrush" Value="#FF2B3B63"/>
            <Setter Property="BorderThickness" Value="1"/>
            <Setter Property="Padding" Value="9,7"/>
            <Setter Property="Height" Value="34"/>
        </Style>

        <Style x:Key="NeonComboItem" TargetType="ComboBoxItem">
            <Setter Property="Foreground" Value="#FFE8F0FF"/>
            <Setter Property="Background" Value="Transparent"/>
            <Setter Property="Padding" Value="10,8"/>
            <Setter Property="Template">
                <Setter.Value>
                    <ControlTemplate TargetType="ComboBoxItem">
                        <Border x:Name="ItemBorder" CornerRadius="6" Padding="{TemplateBinding Padding}"
                                Background="Transparent" BorderBrush="Transparent" BorderThickness="1">
                            <ContentPresenter VerticalAlignment="Center"/>
                        </Border>
                        <ControlTemplate.Triggers>
                            <Trigger Property="IsHighlighted" Value="True">
                                <Setter TargetName="ItemBorder" Property="Background" Value="#FF243A6B"/>
                                <Setter TargetName="ItemBorder" Property="BorderBrush" Value="#FF31F2DC"/>
                            </Trigger>
                            <Trigger Property="IsSelected" Value="True">
                                <Setter TargetName="ItemBorder" Property="Background" Value="#FF354B7D"/>
                            </Trigger>
                        </ControlTemplate.Triggers>
                    </ControlTemplate>
                </Setter.Value>
            </Setter>
        </Style>

        <Style x:Key="NeonCombo" TargetType="ComboBox">
            <Setter Property="ItemContainerStyle" Value="{StaticResource NeonComboItem}"/>
            <Setter Property="Foreground" Value="#FFF2F7FF"/>
            <Setter Property="FontFamily" Value="Bahnschrift, Segoe UI"/>
            <Setter Property="FontSize" Value="13"/>
            <Setter Property="Height" Value="38"/>
            <Setter Property="Template">
                <Setter.Value>
                    <ControlTemplate TargetType="ComboBox">
                        <Grid>
                            <Border x:Name="Border" CornerRadius="8" Background="#FF0A1024"
                                    BorderBrush="#FF334A7C" BorderThickness="1">
                                <Grid>
                                    <ContentPresenter Margin="12,0,34,0" VerticalAlignment="Center"
                                                      IsHitTestVisible="False"
                                                      Content="{TemplateBinding SelectionBoxItem}"
                                                      ContentTemplate="{TemplateBinding SelectionBoxItemTemplate}"
                                                      ContentTemplateSelector="{TemplateBinding ItemTemplateSelector}"/>
                                    <ToggleButton x:Name="DropDownToggle" Focusable="False" ClickMode="Press"
                                                  HorizontalAlignment="Stretch" VerticalAlignment="Stretch"
                                                  Background="Transparent" BorderThickness="0"
                                                  IsChecked="{Binding IsDropDownOpen, Mode=TwoWay, RelativeSource={RelativeSource TemplatedParent}}">
                                        <ToggleButton.Template>
                                            <ControlTemplate TargetType="ToggleButton">
                                                <Grid Background="Transparent">
                                                    <Path Data="M 0 0 L 6 6 L 12 0" Stroke="#FF31F2DC"
                                                          StrokeThickness="2" HorizontalAlignment="Right"
                                                          Margin="0,0,12,0" VerticalAlignment="Center"/>
                                                </Grid>
                                            </ControlTemplate>
                                        </ToggleButton.Template>
                                    </ToggleButton>
                                    <Popup x:Name="PART_Popup" Placement="Bottom" StaysOpen="False"
                                           AllowsTransparency="True" Focusable="False"
                                           IsOpen="{TemplateBinding IsDropDownOpen}">
                                        <Border Margin="0,4,0,0" CornerRadius="8" Background="#FF0A1024"
                                                BorderBrush="#FFFF5BB8" BorderThickness="1" Padding="4">
                                            <Border.Effect>
                                                <DropShadowEffect Color="#FFFF43B5" BlurRadius="18" ShadowDepth="0" Opacity="0.55"/>
                                            </Border.Effect>
                                            <ScrollViewer MaxHeight="260" CanContentScroll="True"
                                                          VerticalScrollBarVisibility="Auto">
                                                <ItemsPresenter/>
                                            </ScrollViewer>
                                        </Border>
                                    </Popup>
                                </Grid>
                            </Border>
                        </Grid>
                        <ControlTemplate.Triggers>
                            <Trigger Property="IsMouseOver" Value="True">
                                <Setter TargetName="Border" Property="BorderBrush" Value="#FFFF5BB8"/>
                            </Trigger>
                            <Trigger Property="IsDropDownOpen" Value="True">
                                <Setter TargetName="Border" Property="BorderBrush" Value="#FF31F2DC"/>
                            </Trigger>
                        </ControlTemplate.Triggers>
                    </ControlTemplate>
                </Setter.Value>
            </Setter>
        </Style>

        <Style x:Key="NeonCheck" TargetType="CheckBox">
            <Setter Property="Foreground" Value="#FFEAF1FF"/>
            <Setter Property="FontFamily" Value="Bahnschrift, Segoe UI"/>
            <Setter Property="FontSize" Value="12"/>
            <Setter Property="Template">
                <Setter.Value>
                    <ControlTemplate TargetType="CheckBox">
                        <BulletDecorator Cursor="Hand">
                            <BulletDecorator.Bullet>
                                <Border x:Name="Bullet" Width="18" Height="18" CornerRadius="4"
                                        Background="#FF0B1024" BorderBrush="#FF334A7C" BorderThickness="1" Margin="0,0,10,0">
                                    <Path x:Name="Check" Data="M 3 9 L 7 13 L 15 4" Stroke="#FF07111B"
                                          StrokeThickness="2" Visibility="Collapsed"/>
                                </Border>
                            </BulletDecorator.Bullet>
                            <ContentPresenter VerticalAlignment="Center"/>
                        </BulletDecorator>
                        <ControlTemplate.Triggers>
                            <Trigger Property="IsChecked" Value="True">
                                <Setter TargetName="Bullet" Property="Background" Value="#FF31F2DC"/>
                                <Setter TargetName="Check" Property="Visibility" Value="Visible"/>
                            </Trigger>
                            <Trigger Property="IsMouseOver" Value="True">
                                <Setter TargetName="Bullet" Property="BorderBrush" Value="#FFFF5BB8"/>
                            </Trigger>
                        </ControlTemplate.Triggers>
                    </ControlTemplate>
                </Setter.Value>
            </Setter>
        </Style>

        <Style TargetType="Button">
            <Setter Property="FontFamily" Value="Bahnschrift, Segoe UI"/>
            <Setter Property="Foreground" Value="#FFEAF1FF"/>
            <Setter Property="Background" Value="#FF172244"/>
            <Setter Property="BorderBrush" Value="#FF334A7C"/>
            <Setter Property="BorderThickness" Value="1"/>
            <Setter Property="Cursor" Value="Hand"/>
        </Style>
    </Window.Resources>

    <Border CornerRadius="18" BorderBrush="#FF33406B" BorderThickness="1" Background="{StaticResource NightBrush}">
        <Grid>
            <Grid.RowDefinitions>
                <RowDefinition Height="112"/>
                <RowDefinition Height="*"/>
                <RowDefinition Height="42"/>
            </Grid.RowDefinitions>

            <!-- Header -->
            <Grid x:Name="HeaderBar" Grid.Row="0" Cursor="Hand">
                <Canvas ClipToBounds="True">
                    <Ellipse Canvas.Left="802" Canvas.Top="-80" Width="300" Height="300"
                             Fill="{StaticResource SunBrush}" Opacity="0.92">
                        <Ellipse.Effect>
                            <DropShadowEffect Color="#FFFF5E8A" BlurRadius="42" ShadowDepth="0" Opacity="0.72"/>
                        </Ellipse.Effect>
                    </Ellipse>
                    <Rectangle Canvas.Left="0" Canvas.Top="66" Width="1280" Height="46" Fill="#FF0A0D1E" Opacity="0.88"/>
                    <Rectangle Canvas.Left="746" Canvas.Top="54" Width="40" Height="58" Fill="#FF0B1026"/>
                    <Rectangle Canvas.Left="790" Canvas.Top="28" Width="58" Height="84" Fill="#FF0B1026"/>
                    <Rectangle Canvas.Left="852" Canvas.Top="62" Width="36" Height="50" Fill="#FF0B1026"/>
                    <Rectangle Canvas.Left="892" Canvas.Top="42" Width="68" Height="70" Fill="#FF0B1026"/>
                    <Rectangle Canvas.Left="964" Canvas.Top="68" Width="44" Height="44" Fill="#FF0B1026"/>
                    <Rectangle Canvas.Left="1012" Canvas.Top="24" Width="56" Height="88" Fill="#FF0B1026"/>
                    <Rectangle Canvas.Left="1072" Canvas.Top="58" Width="64" Height="54" Fill="#FF0B1026"/>
                    <Path Data="M 0,112 L 0,94 L 1280,94 L 1280,112 Z" Fill="#FF070A16"/>
                </Canvas>

                <StackPanel Margin="28,20,0,0" VerticalAlignment="Top">
                    <TextBlock Text="NEON COAST" FontSize="40" FontWeight="Bold">
                        <TextBlock.Effect>
                            <DropShadowEffect Color="#FFFF43B5" BlurRadius="18" ShadowDepth="0" Opacity="0.82"/>
                        </TextBlock.Effect>
                    </TextBlock>
                    <TextBlock Text="RUNTIME  //  LOW-RIDER EDITION" Margin="2,3,0,0"
                               FontSize="12" Foreground="{StaticResource Muted}"/>
                </StackPanel>

                <StackPanel Orientation="Horizontal" HorizontalAlignment="Right" VerticalAlignment="Top" Margin="0,14,18,0">
                    <Button x:Name="MinButton" Width="34" Height="28" Content="_" FontSize="16" Margin="0,0,8,0"/>
                    <Button x:Name="CloseButton" Width="34" Height="28" Content="X" FontSize="13"
                            BorderBrush="#FFFF5BB8" Foreground="#FFFF5BB8"/>
                </StackPanel>
            </Grid>

            <!-- Content -->
            <Grid Grid.Row="1" Margin="24,8,24,10">
                <Grid.ColumnDefinitions>
                    <ColumnDefinition Width="1.02*"/>
                    <ColumnDefinition Width="0.98*"/>
                </Grid.ColumnDefinitions>

                <!-- Left: setup -->
                <Border Grid.Column="0" CornerRadius="14" Background="{StaticResource PanelBrush}"
                        BorderBrush="#FF2A3C67" BorderThickness="1" Padding="20">
                    <ScrollViewer VerticalScrollBarVisibility="Auto">
                        <StackPanel>
                            <TextBlock Text="SETUP" FontSize="18" FontWeight="Bold" Foreground="{StaticResource Cyan}"/>
                            <TextBlock Text="Pick the fork, save slot, and road ahead." Margin="0,3,0,16"
                                       FontSize="12" Foreground="{StaticResource Muted}"/>

                            <TextBlock Text="FORK / BUILD" FontSize="11" Foreground="{StaticResource Muted}" Margin="0,0,0,5"/>
                            <Grid Margin="0,0,0,13">
                                <Grid.ColumnDefinitions>
                                    <ColumnDefinition Width="*"/>
                                    <ColumnDefinition Width="88"/>
                                </Grid.ColumnDefinitions>
                                <ComboBox x:Name="ForkBox" Grid.Column="0" Style="{StaticResource NeonCombo}"/>
                                <Button x:Name="BrowseFork" Grid.Column="1" Margin="8,0,0,0" Height="38" Content="CUSTOM"/>
                            </Grid>
                            <StackPanel Orientation="Horizontal" Margin="0,-6,0,13">
                                <Button x:Name="UmbraButton" Height="30" Padding="12,0" Content="GET UMBRA / BLACKSHIFT"
                                        ToolTip="Clone and build Alazuriel/UMBRA branch blackshift, then select it."/>
                                <Button x:Name="UmbraRepoButton" Height="30" Margin="8,0,0,0" Padding="12,0"
                                        Content="OPEN REPO" ToolTip="Open the UMBRA blackshift page in your browser."/>
                            </StackPanel>

                            <TextBlock Text="SAVE SLOT" FontSize="11" Foreground="{StaticResource Muted}" Margin="0,0,0,5"/>
                            <ComboBox x:Name="SaveBox" Margin="0,0,0,13" Style="{StaticResource NeonCombo}" SelectedIndex="0">
                                <ComboBoxItem Content="First launch (No save file)"/>
                                <ComboBoxItem Content="CHAPTER 1 - Boat Scene"/>
                                <ComboBoxItem Content="CHAPTER 1 - Jason's House"/>
                                <ComboBoxItem Content="7952987A - 70 percent"/>
                            </ComboBox>

                            <Grid Margin="0,0,0,13">
                                <Grid.ColumnDefinitions>
                                    <ColumnDefinition Width="*"/>
                                    <ColumnDefinition Width="*"/>
                                </Grid.ColumnDefinitions>
                                <StackPanel Grid.Column="0" Margin="0,0,8,0">
                                    <TextBlock Text="CONSOLE" FontSize="11" Foreground="{StaticResource Muted}" Margin="0,0,0,5"/>
                                    <ComboBox x:Name="ConsoleBox" Style="{StaticResource NeonCombo}" SelectedIndex="0">
                                        <ComboBoxItem Content="series-s"/>
                                        <ComboBoxItem Content="series-x"/>
                                    </ComboBox>
                                </StackPanel>
                                <StackPanel Grid.Column="1" Margin="8,0,0,0">
                                    <TextBlock Text="DISPLAY MODE" FontSize="11" Foreground="{StaticResource Muted}" Margin="0,0,0,5"/>
                                    <ComboBox x:Name="ResolutionBox" Style="{StaticResource NeonCombo}" SelectedIndex="0">
                                        <ComboBoxItem Content="1280x720"/>
                                        <ComboBoxItem Content="1920x1080"/>
                                        <ComboBoxItem Content="2560x1440"/>
                                        <ComboBoxItem Content="3840x2160"/>
                                    </ComboBox>
                                </StackPanel>
                            </Grid>

                            <Grid Margin="0,0,0,13">
                                <Grid.ColumnDefinitions>
                                    <ColumnDefinition Width="*"/>
                                    <ColumnDefinition Width="*"/>
                                </Grid.ColumnDefinitions>
                                <StackPanel Grid.Column="0" Margin="0,0,8,0">
                                    <TextBlock Text="SESSION LENGTH" FontSize="11" Foreground="{StaticResource Muted}" Margin="0,0,0,5"/>
                                    <ComboBox x:Name="SessionBox" Style="{StaticResource NeonCombo}" SelectedIndex="1">
                                        <ComboBoxItem Content="5 min"/>
                                        <ComboBoxItem Content="10 min"/>
                                        <ComboBoxItem Content="15 min"/>
                                        <ComboBoxItem Content="30 min"/>
                                        <ComboBoxItem Content="Unlimited"/>
                                    </ComboBox>
                                </StackPanel>
                                <StackPanel Grid.Column="1" Margin="8,0,0,0">
                                    <TextBlock Text="DRIVE PROFILE" FontSize="11" Foreground="{StaticResource Muted}" Margin="0,0,0,5"/>
                                    <ComboBox x:Name="ProfileBox" Style="{StaticResource NeonCombo}" SelectedIndex="0">
                                        <ComboBoxItem Content="Balanced"/>
                                        <ComboBoxItem Content="Shader Boost"/>
                                        <ComboBoxItem Content="AMD Tuned"/>
                                        <ComboBoxItem Content="Texture Boost"/>
                                        <ComboBoxItem Content="Diagnostics"/>
                                    </ComboBox>
                                </StackPanel>
                            </Grid>

                            <TextBlock Text="GAME EXECUTABLE" FontSize="11" Foreground="{StaticResource Muted}" Margin="0,0,0,5"/>
                            <Grid Margin="0,0,0,14">
                                <Grid.ColumnDefinitions>
                                    <ColumnDefinition Width="*"/>
                                    <ColumnDefinition Width="88"/>
                                </Grid.ColumnDefinitions>
                                <TextBox x:Name="GamePath" Grid.Column="0" Text=""/>
                                <Button x:Name="BrowseGame" Grid.Column="1" Margin="8,0,0,0" Content="BROWSE"/>
                            </Grid>

                            <TextBlock x:Name="ProfileSummary" TextWrapping="Wrap" MinHeight="52" FontSize="12"
                                       Foreground="#FFC9D5F2" Text="Balanced: controlled baseline settings."/>
                            <TextBlock x:Name="PathStatus" Margin="0,10,0,0" FontSize="12" Foreground="{StaticResource Pink}"
                                       Text="Checking paths..."/>
                        </StackPanel>
                    </ScrollViewer>
                </Border>

                <!-- Right: tuning + console -->
                <Border Grid.Column="1" CornerRadius="14" Background="{StaticResource PanelBrush}"
                        BorderBrush="#FF2A3C67" BorderThickness="1" Padding="20" Margin="16,0,0,0">
                    <Grid>
                        <Grid.RowDefinitions>
                            <RowDefinition Height="Auto"/>
                            <RowDefinition Height="*"/>
                            <RowDefinition Height="Auto"/>
                        </Grid.RowDefinitions>

                        <StackPanel Grid.Row="0">
                            <TextBlock Text="TUNING" FontSize="18" FontWeight="Bold" Foreground="{StaticResource Pink}"/>
                            <TextBlock Text="Original neon-coast styling. No official game artwork or marks."
                                       Margin="0,3,0,14" FontSize="11" Foreground="{StaticResource Muted}" TextWrapping="Wrap"/>

                            <Grid Margin="0,0,0,10">
                                <Grid.ColumnDefinitions>
                                    <ColumnDefinition Width="*"/>
                                    <ColumnDefinition Width="*"/>
                                </Grid.ColumnDefinitions>
                                <StackPanel Grid.Column="0" Margin="0,0,8,0">
                                    <TextBlock Text="TARGET FPS" FontSize="11" Foreground="{StaticResource Muted}" Margin="0,0,0,5"/>
                                    <ComboBox x:Name="TargetFpsBox" Style="{StaticResource NeonCombo}" SelectedIndex="0">
                                        <ComboBoxItem Content="Off"/>
                                        <ComboBoxItem Content="30"/>
                                        <ComboBoxItem Content="45"/>
                                        <ComboBoxItem Content="60"/>
                                        <ComboBoxItem Content="90"/>
                                        <ComboBoxItem Content="120"/>
                                        <ComboBoxItem Content="144"/>
                                    </ComboBox>
                                </StackPanel>
                                <StackPanel Grid.Column="1" Margin="8,0,0,0">
                                    <TextBlock Text="PRIORITY" FontSize="11" Foreground="{StaticResource Muted}" Margin="0,0,0,5"/>
                                    <ComboBox x:Name="PriorityBox" Style="{StaticResource NeonCombo}" SelectedIndex="0">
                                        <ComboBoxItem Content="FPS focus"/>
                                        <ComboBoxItem Content="Graphics focus"/>
                                    </ComboBox>
                                </StackPanel>
                            </Grid>

                            <Grid Margin="0,0,0,10">
                                <Grid.ColumnDefinitions>
                                    <ColumnDefinition Width="*"/>
                                    <ColumnDefinition Width="*"/>
                                </Grid.ColumnDefinitions>
                                <StackPanel Grid.Column="0" Margin="0,0,8,0">
                                    <TextBlock Text="RAYTRACING" FontSize="11" Foreground="{StaticResource Muted}" Margin="0,0,0,5"/>
                                    <ComboBox x:Name="RayTracingBox" Style="{StaticResource NeonCombo}" SelectedIndex="1">
                                        <ComboBoxItem Content="Yes"/>
                                        <ComboBoxItem Content="No"/>
                                    </ComboBox>
                                </StackPanel>
                                <StackPanel Grid.Column="1" Margin="8,0,0,0">
                                    <TextBlock Text="FRAME GENERATION" FontSize="11" Foreground="{StaticResource Muted}" Margin="0,0,0,5"/>
                                    <ComboBox x:Name="FramegenBox" Style="{StaticResource NeonCombo}" SelectedIndex="1">
                                        <ComboBoxItem Content="Yes"/>
                                        <ComboBoxItem Content="No"/>
                                    </ComboBox>
                                </StackPanel>
                            </Grid>

                            <TextBlock Text="Frame generation is currently refused by the runtime; this choice is saved as a preference only."
                                       FontSize="10" Foreground="#FF9DA9C7" TextWrapping="Wrap" Margin="0,0,0,10"/>

                            <CheckBox x:Name="PreloadCheck" Style="{StaticResource NeonCheck}"
                                      Content="Preload shaders + pipelines before launch"/>
                        </StackPanel>

                        <Border Grid.Row="1" CornerRadius="10" Background="#FF070B18" BorderBrush="#FF22315A"
                                BorderThickness="1" Padding="12" Margin="0,14,0,0">
                            <TextBox x:Name="StatusLog" IsReadOnly="True" AcceptsReturn="True" Background="Transparent"
                                     BorderThickness="0" Padding="2" VerticalScrollBarVisibility="Auto"
                                     TextWrapping="Wrap" FontSize="12" Foreground="#FFB8F7EC"/>
                        </Border>

                        <StackPanel Grid.Row="2" Margin="0,14,0,0">
                            <Button x:Name="LaunchButton" Height="56" FontSize="18" FontWeight="Bold"
                                    Content="LAUNCH SESSION" BorderThickness="0" Foreground="#FF07111B"
                                    Background="{StaticResource LaunchBrush}">
                                <Button.Effect>
                                    <DropShadowEffect Color="#FFFF43B5" BlurRadius="18" ShadowDepth="0" Opacity="0.55"/>
                                </Button.Effect>
                            </Button>
                            <Button x:Name="OpenLogsButton" Height="30" Margin="0,10,0,0" FontSize="12"
                                    Content="OPEN LOG FOLDER"/>
                        </StackPanel>
                    </Grid>
                </Border>
            </Grid>

            <Grid Grid.Row="2" Margin="28,0,28,8">
                <TextBlock Text="VIctory runtime console  -  reversible profiles  -  no pagefile changes"
                           VerticalAlignment="Center" FontSize="11" Foreground="#FF7186AE"/>
                <TextBlock x:Name="ClockText" HorizontalAlignment="Right" VerticalAlignment="Center"
                           FontSize="11" Foreground="#FF7186AE"/>
            </Grid>
        </Grid>
    </Border>
</Window>
'@

$xmlReader = [System.Xml.XmlReader]::Create([System.IO.StringReader]::new($xaml))
$window = [System.Windows.Markup.XamlReader]::Load($xmlReader)

$names = @(
    'RootWindow', 'HeaderBar', 'MinButton', 'CloseButton', 'ForkBox', 'BrowseFork', 'UmbraButton',
    'UmbraRepoButton', 'GamePath',
    'BrowseGame', 'SaveBox', 'ConsoleBox', 'ResolutionBox', 'SessionBox', 'ProfileBox',
    'TargetFpsBox', 'PriorityBox', 'RayTracingBox', 'FramegenBox', 'PreloadCheck',
    'ProfileSummary', 'PathStatus', 'StatusLog', 'LaunchButton', 'OpenLogsButton', 'ClockText'
)
$ui = @{}
foreach ($name in $names) { $ui[$name] = $window.FindName($name) }

$cfg = Get-LauncherConfig

function Select-ByContent {
    param([System.Windows.Controls.ComboBox]$Combo, [string]$Value, [int]$DefaultIndex)
    if ($Value) {
        for ($i = 0; $i -lt $Combo.Items.Count; $i++) {
            $item = $Combo.Items[$i]
            $content = if ($item -is [System.Windows.Controls.ComboBoxItem]) { [string]$item.Content } else { [string]$item }
            if ($content -eq $Value) { $Combo.SelectedIndex = $i; return }
        }
    }
    $Combo.SelectedIndex = $DefaultIndex
}

function Add-ForkItem {
    param([string]$Path)
    if (-not $Path -or -not (Test-Path -LiteralPath $Path -PathType Leaf)) { return }
    foreach ($existing in $ui.ForkBox.Items) {
        if ($existing.Tag -eq $Path) { return }
    }
    $item = [System.Windows.Controls.ComboBoxItem]::new()
    $item.Content = Get-ForkLabel -Path $Path
    $item.Tag = $Path
    $item.ToolTip = $Path
    [void]$ui.ForkBox.Items.Add($item)
}

function Start-UmbraInstall {
    if ($script:InstallJob -and $script:InstallJob.State -eq 'Running') {
        Write-Status 'UMBRA install is already running.'
        return
    }
    if (Test-Path -LiteralPath $UmbraExe -PathType Leaf) {
        Add-ForkItem -Path $UmbraExe
        for ($i = 0; $i -lt $ui.ForkBox.Items.Count; $i++) {
            if ($ui.ForkBox.Items[$i].Tag -eq $UmbraExe) { $ui.ForkBox.SelectedIndex = $i; break }
        }
        Write-Status "UMBRA blackshift build already exists and is selected: $UmbraExe"
        return
    }

    $gitExe = (Get-Command git -ErrorAction SilentlyContinue).Source
    $cargoExe = (Get-Command cargo -ErrorAction SilentlyContinue).Source
    if (-not $gitExe -or -not $cargoExe) {
        Write-Status 'UMBRA install needs both git and cargo on PATH.'
        return
    }

    New-Item -ItemType Directory -Path $LogDir -Force | Out-Null
    $stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
    $logPath = Join-Path $LogDir "umbra-install-$stamp.log"
    $script:InstallLogPath = $logPath
    Add-Content -LiteralPath $logPath -Value ("[{0}] UMBRA blackshift install" -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'))

    $script:InstallJob = Start-Job -ScriptBlock {
        param($GitExe, $CargoExe, $RepoUrl, $Branch, $Dir, $ExpectedExe, $LogPath)

        function Write-InstallLog {
            param($Message)
            Add-Content -LiteralPath $LogPath -Value ("[{0}] {1}" -f (Get-Date -Format 'HH:mm:ss'), $Message)
        }

        try {
            if (-not (Test-Path -LiteralPath $Dir)) {
                Write-InstallLog "Cloning $RepoUrl ($Branch) into $Dir"
                & $GitExe clone --branch $Branch --single-branch $RepoUrl $Dir 2>&1 | ForEach-Object { Write-InstallLog $_.ToString() }
                if ($LASTEXITCODE -ne 0) { throw "git clone failed with exit code $LASTEXITCODE" }
            } else {
                Write-InstallLog "Source directory already exists: $Dir"
            }

            Write-InstallLog 'Building diagnostics runtime with cargo.'
            Push-Location $Dir
            try {
                & $CargoExe build --locked --profile diag -p victory --features diagnostics 2>&1 | ForEach-Object { Write-InstallLog $_.ToString() }
                if ($LASTEXITCODE -ne 0) { throw "cargo build failed with exit code $LASTEXITCODE" }
            } finally {
                Pop-Location
            }

            if (-not (Test-Path -LiteralPath $ExpectedExe -PathType Leaf)) {
                throw "Build finished but $ExpectedExe was not found"
            }
            Write-InstallLog "UMBRA ready: $ExpectedExe"
        } catch {
            Write-InstallLog "UMBRA INSTALL FAILED: $($_.Exception.Message)"
        }
    } -ArgumentList $gitExe, $cargoExe, $UmbraRepoUrl, $UmbraBranch, $UmbraDir, $UmbraExe, $logPath

    Write-Status "UMBRA blackshift install started in the background. Log: $logPath"
}

foreach ($path in (Get-ForkPaths)) { Add-ForkItem -Path $path }
$configuredRuntime = if ($cfg.runtime) { [string]$cfg.runtime } else { $DefaultRuntime }
Add-ForkItem -Path $configuredRuntime
for ($i = 0; $i -lt $ui.ForkBox.Items.Count; $i++) {
    if ($ui.ForkBox.Items[$i].Tag -eq $configuredRuntime) { $ui.ForkBox.SelectedIndex = $i; break }
}
if ($ui.ForkBox.SelectedIndex -lt 0 -and $ui.ForkBox.Items.Count -gt 0) { $ui.ForkBox.SelectedIndex = 0 }

$ui.GamePath.Text = if ($cfg.game) { [string]$cfg.game } else { $DefaultGame }
Select-ByContent -Combo $ui.SaveBox -Value $cfg.save_slot -DefaultIndex 0
Select-ByContent -Combo $ui.ConsoleBox -Value $cfg.console -DefaultIndex 0
Select-ByContent -Combo $ui.ResolutionBox -Value $cfg.resolution -DefaultIndex 0
Select-ByContent -Combo $ui.SessionBox -Value $cfg.session_length -DefaultIndex 1
Select-ByContent -Combo $ui.ProfileBox -Value $cfg.profile -DefaultIndex 0
Select-ByContent -Combo $ui.TargetFpsBox -Value $cfg.target_fps -DefaultIndex 0
Select-ByContent -Combo $ui.PriorityBox -Value $cfg.priority -DefaultIndex 0
Select-ByContent -Combo $ui.RayTracingBox -Value $cfg.raytracing -DefaultIndex 1
Select-ByContent -Combo $ui.FramegenBox -Value $cfg.framegen -DefaultIndex 1
$ui.PreloadCheck.IsChecked = [bool]$cfg.preload

function Write-Status {
    param([string]$Message)
    $line = '[{0}] {1}' -f (Get-Date -Format 'HH:mm:ss'), $Message
    $ui.StatusLog.AppendText($line + [Environment]::NewLine)
    $ui.StatusLog.ScrollToEnd()
}

function Get-ComboValue {
    param([System.Windows.Controls.ComboBox]$Combo)
    if ($null -eq $Combo.SelectedItem) { return '' }
    if ($Combo.SelectedItem -is [System.Windows.Controls.ComboBoxItem]) { return [string]$Combo.SelectedItem.Content }
    return [string]$Combo.SelectedItem
}

function Get-SelectedRuntime {
    if ($null -eq $ui.ForkBox.SelectedItem) { return '' }
    return [string]$ui.ForkBox.SelectedItem.Tag
}

$script:LogWriter = $null
$script:LogPath = $null
$script:OutputSubscription = $null
$script:ErrorSubscription = $null
$script:InstallJob = $null
$script:InstallLogPath = $null

function New-SessionLog {
    param([string]$Label)

    if ($script:LogWriter) { Close-SessionLog }
    New-Item -ItemType Directory -Path $LogDir -Force | Out-Null
    $stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
    $path = Join-Path $LogDir ("$Label-$stamp.log")
    $writer = [System.IO.StreamWriter]::new($path, $false)
    $script:LogWriter = [System.IO.TextWriter]::Synchronized($writer)
    $script:LogPath = $path
    return $path
}

function Write-Log {
    param([string]$Message)
    if (-not $script:LogWriter) { return }
    try {
        $script:LogWriter.WriteLine($Message)
        $script:LogWriter.Flush()
    } catch { }
}

function Close-SessionLog {
    foreach ($sub in @($script:OutputSubscription, $script:ErrorSubscription)) {
        if ($sub) { Unregister-Event -SubscriptionId $sub.Id -ErrorAction SilentlyContinue }
    }
    $script:OutputSubscription = $null
    $script:ErrorSubscription = $null
    if ($script:LogWriter) {
        try {
            $script:LogWriter.Flush()
            $script:LogWriter.Dispose()
        } catch { }
        $script:LogWriter = $null
    }
}

function Start-LoggedProcess {
    param(
        [string]$FilePath,
        [string]$Arguments,
        [string]$WorkingDirectory,
        [hashtable]$Environment,
        [string]$Label,
        [string]$Description
    )

    $logPath = New-SessionLog -Label $Label
    Write-Log ("[{0}] {1}" -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $Description)
    Write-Log "Runtime: $FilePath"
    Write-Log "Arguments: $Arguments"
    Write-Log "WorkingDirectory: $WorkingDirectory"
    Write-Log "PowerShell: $($PSVersionTable.PSVersion)"
    Write-Log "OS: $([Environment]::OSVersion.VersionString)"
    foreach ($key in ($Environment.Keys | Sort-Object)) {
        Write-Log ("ENV {0}={1}" -f $key, $Environment[$key])
    }

    $psi = [System.Diagnostics.ProcessStartInfo]::new()
    $psi.FileName = $FilePath
    $psi.WorkingDirectory = $WorkingDirectory
    $psi.UseShellExecute = $false
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    foreach ($key in $Environment.Keys) { $psi.EnvironmentVariables[$key] = [string]$Environment[$key] }
    $psi.Arguments = $Arguments

    $process = [System.Diagnostics.Process]::Start($psi)
    $writer = $script:LogWriter
    $script:OutputSubscription = Register-ObjectEvent -InputObject $process -EventName OutputDataReceived -MessageData $writer -Action {
        if ($null -ne $EventArgs.Data) {
            try {
                $Event.MessageData.WriteLine($EventArgs.Data)
                $Event.MessageData.Flush()
            } catch { }
        }
    }
    $script:ErrorSubscription = Register-ObjectEvent -InputObject $process -EventName ErrorDataReceived -MessageData $writer -Action {
        if ($null -ne $EventArgs.Data) {
            try {
                $Event.MessageData.WriteLine('ERR ' + $EventArgs.Data)
                $Event.MessageData.Flush()
            } catch { }
        }
    }
    $process.BeginOutputReadLine()
    $process.BeginErrorReadLine()
    Write-Log "Started PID $($process.Id)"

    return [pscustomobject]@{ Process = $process; LogPath = $logPath }
}

function Update-PathStatus {
    $runtimeOk = Test-Path -LiteralPath (Get-SelectedRuntime) -PathType Leaf
    $gameOk = Test-Path -LiteralPath $ui.GamePath.Text -PathType Leaf
    if ($runtimeOk -and $gameOk) {
        $ui.PathStatus.Text = 'STATUS: fork and game found - ready to launch'
        $ui.PathStatus.Foreground = [System.Windows.Media.Brushes]::MediumSpringGreen
    } else {
        $missing = @()
        if (-not $runtimeOk) { $missing += 'fork' }
        if (-not $gameOk) { $missing += 'game' }
        $ui.PathStatus.Text = 'STATUS: missing ' + ($missing -join ' + ')
        $ui.PathStatus.Foreground = [System.Windows.Media.Brushes]::HotPink
    }
}

function Update-ProfileSummary {
    $profile = Get-ComboValue $ui.ProfileBox
    $priority = Get-ComboValue $ui.PriorityBox
    switch ($profile) {
        'Shader Boost' { $text = 'Shader Boost: opt-in 16 pipeline workers.' }
        'AMD Tuned' { $text = 'AMD Tuned: 16 workers, texture 192, window budget 96 MB (validated opt-in).' }
        'Texture Boost' { $text = 'Texture Boost: checks texture memory more often (experimental).' }
        'Diagnostics' { $text = 'Diagnostics: fuller D3D12 debug and 1-second memory logging.' }
        default { $text = 'Balanced: controlled baseline settings.' }
    }
    switch ($priority) {
        'FPS focus' { $text += ' FPS focus lowers texture ceiling/window budget.' }
        'Graphics focus' { $text += ' Graphics focus raises texture ceiling/window budget.' }
    }
    $ui.ProfileSummary.Text = $text
}

function Select-Exe {
    param([string]$InitialPath)
    $dialog = [Microsoft.Win32.OpenFileDialog]::new()
    $dialog.Title = 'Select executable'
    $dialog.Filter = 'Executable (*.exe)|*.exe|All files (*.*)|*.*'
    if (Test-Path -LiteralPath $InitialPath -PathType Leaf) { $dialog.InitialDirectory = Split-Path -Parent $InitialPath }
    if ($dialog.ShowDialog()) { return $dialog.FileName }
    return $null
}

function Apply-SaveSelection {
    param([string]$Selection)

    if ($Selection -eq 'First launch (No save file)') {
        Write-Status 'First launch: existing save directory left untouched.'
        return $true
    }

    $answer = [System.Windows.MessageBox]::Show(
        "Load save '$Selection'? This overwrites matching files in:`n$SaveTarget",
        'NEON COAST // SAVE SLOT',
        [System.Windows.MessageBoxButton]::YesNo,
        [System.Windows.MessageBoxImage]::Warning
    )
    if ($answer -ne [System.Windows.MessageBoxResult]::Yes) {
        Write-Status 'Save load cancelled.'
        return $false
    }

    try {
        if ($Selection -eq '7952987A - 70 percent') {
            $source = $SaveSources[$Selection]
            if (-not (Test-Path -LiteralPath $source -PathType Container)) { throw "Missing save source: $source" }
            New-Item -ItemType Directory -Path $DataDir -Force | Out-Null
            Get-ChildItem -LiteralPath $source -Force | Copy-Item -Destination $DataDir -Recurse -Force
        } else {
            $source = $SaveSources[$Selection]
            if (-not (Test-Path -LiteralPath $source -PathType Container)) { throw "Missing save source: $source" }
            New-Item -ItemType Directory -Path $SaveTarget -Force | Out-Null
            Copy-Item -LiteralPath $source -Destination $SaveTarget -Recurse -Force
        }
        Write-Status "Save slot loaded: $Selection"
        return $true
    } catch {
        Write-Status "SAVE LOAD FAILED: $($_.Exception.Message)"
        return $false
    }
}

function Invoke-Preload {
    param([string]$Runtime, [hashtable]$Environment)

    try {
        Write-Status 'Preloading pipelines with: warm --used (this can take a while).'
        $result = Start-LoggedProcess -FilePath $Runtime -Arguments 'warm --used' `
            -WorkingDirectory (Split-Path -Parent $Runtime) -Environment $Environment `
            -Label 'warm' -Description 'Preload: warm --used'
        [void]$result.Process.WaitForExit()
        $exitCode = $result.Process.ExitCode
        Write-Log "Preload exited with code $exitCode"
        Write-Status "Preload finished with exit code $exitCode. Log: $($result.LogPath)"
    } catch {
        Write-Status "PRELOAD FAILED: $($_.Exception.Message)"
        Write-Log "PRELOAD FAILED: $($_.Exception.Message)"
    } finally {
        Close-SessionLog
    }
}

$ui.HeaderBar.Add_MouseLeftButtonDown({ $window.DragMove() })
$ui.MinButton.Add_Click({ $window.WindowState = [System.Windows.WindowState]::Minimized })
$ui.CloseButton.Add_Click({ $window.Close() })
$ui.ForkBox.Add_SelectionChanged({ Update-PathStatus })
$ui.GamePath.Add_TextChanged({ Update-PathStatus })
$ui.ProfileBox.Add_SelectionChanged({ Update-ProfileSummary })
$ui.PriorityBox.Add_SelectionChanged({ Update-ProfileSummary })

$ui.BrowseFork.Add_Click({
    $selected = Select-Exe -InitialPath (Get-SelectedRuntime)
    if ($selected) {
        Add-ForkItem -Path $selected
        for ($i = 0; $i -lt $ui.ForkBox.Items.Count; $i++) {
            if ($ui.ForkBox.Items[$i].Tag -eq $selected) { $ui.ForkBox.SelectedIndex = $i; break }
        }
        Write-Status "Custom fork set: $selected"
    }
})

$ui.UmbraButton.Add_Click({ Start-UmbraInstall })
$ui.UmbraRepoButton.Add_Click({ Start-Process $UmbraRepoPage })

$ui.BrowseGame.Add_Click({
    $selected = Select-Exe -InitialPath $ui.GamePath.Text
    if ($selected) {
        $ui.GamePath.Text = $selected
        Write-Status "Game path set: $selected"
    }
})

$ui.OpenLogsButton.Add_Click({
    if (-not (Test-Path -LiteralPath $LogDir)) { New-Item -ItemType Directory -Path $LogDir | Out-Null }
    Start-Process explorer.exe $LogDir
})

$ui.LaunchButton.Add_Click({
    $runtime = Get-SelectedRuntime
    $game = $ui.GamePath.Text.Trim()
    if (-not (Test-Path -LiteralPath $runtime -PathType Leaf)) { Write-Status 'LAUNCH BLOCKED: no fork selected.'; return }
    if (-not (Test-Path -LiteralPath $game -PathType Leaf)) { Write-Status 'LAUNCH BLOCKED: game executable was not found.'; return }

    $saveSlot = Get-ComboValue $ui.SaveBox
    if (-not (Apply-SaveSelection -Selection $saveSlot)) { return }

    $profile = Get-ComboValue $ui.ProfileBox
    $consoleMode = Get-ComboValue $ui.ConsoleBox
    $resolution = Get-ComboValue $ui.ResolutionBox
    $targetFps = Get-ComboValue $ui.TargetFpsBox
    $rayTracing = Get-ComboValue $ui.RayTracingBox
    $framegen = Get-ComboValue $ui.FramegenBox
    $priority = Get-ComboValue $ui.PriorityBox
    $sessionLength = Get-ComboValue $ui.SessionBox
    $preload = [bool]$ui.PreloadCheck.IsChecked

    $environment = Get-LaunchEnvironment -Game $game -ConsoleMode $consoleMode -Resolution $resolution `
        -Profile $profile -TargetFps $targetFps -RayTracing $rayTracing -Priority $priority

    Save-LauncherConfig -Runtime $runtime -Game $game -Profile $profile -ConsoleMode $consoleMode `
        -Resolution $resolution -SaveSlot $saveSlot -TargetFps $targetFps -Framegen $framegen `
        -RayTracing $rayTracing -Priority $priority -SessionLength $sessionLength -Preload $preload

    if ($script:Session -and -not $script:Session.Process.HasExited) {
        Write-Status 'LAUNCH BLOCKED: a session is already running.'
        return
    }

    if ($preload) { Invoke-Preload -Runtime $runtime -Environment $environment }

    $arguments = (@('run', '--console', $consoleMode, ('"' + $game + '"'), '--execute') -join ' ')

    try {
        $result = Start-LoggedProcess -FilePath $runtime -Arguments $arguments `
            -WorkingDirectory (Split-Path -Parent $runtime) -Environment $environment `
            -Label 'run' -Description "Session: $profile / $consoleMode / $resolution / $sessionLength"
        $script:Session = @{
            Process  = $result.Process
            LogPath  = $result.LogPath
            Deadline = if ($sessionLength -eq 'Unlimited') { $null } else { (Get-Date).AddMinutes([double]($sessionLength -replace '[^0-9]', '')) }
            Length   = $sessionLength
        }
        Write-Log "Target FPS: $targetFps | RT: $rayTracing | Framegen: $framegen (preference only) | Priority: $priority"
        Write-Status "Launched $profile / $consoleMode / $resolution / $sessionLength (PID $($result.Process.Id))."
        Write-Status "Log: $($result.LogPath)"
        Write-Status "Target FPS: $targetFps | RT: $rayTracing | Framegen: $framegen (preference only) | Priority: $priority"
    } catch {
        Write-Status "LAUNCH FAILED: $($_.Exception.Message)"
        Write-Log "LAUNCH FAILED: $($_.Exception.Message)"
        Close-SessionLog
    }
})

Update-ProfileSummary
Update-PathStatus
Write-Status 'NEON COAST runtime console ready.'
Write-Status 'No game process is started until LAUNCH SESSION is pressed.'
Write-Status 'Recommended run length: 5 min for comparisons, 10 min for normal validation.'
Write-Status "Logs are saved in: $LogDir"

$script:Session = $null
$script:timer = [System.Windows.Threading.DispatcherTimer]::new()
$script:timer.Interval = [TimeSpan]::FromSeconds(1)
$script:timer.Add_Tick({
    $ui.ClockText.Text = Get-Date -Format 'yyyy-MM-dd  HH:mm:ss'

    if ($script:InstallJob -and $script:InstallJob.State -ne 'Running') {
        [void](Receive-Job $script:InstallJob -ErrorAction SilentlyContinue)
        Remove-Job $script:InstallJob -Force -ErrorAction SilentlyContinue
        $script:InstallJob = $null
        if (Test-Path -LiteralPath $UmbraExe -PathType Leaf) {
            Add-ForkItem -Path $UmbraExe
            for ($i = 0; $i -lt $ui.ForkBox.Items.Count; $i++) {
                if ($ui.ForkBox.Items[$i].Tag -eq $UmbraExe) { $ui.ForkBox.SelectedIndex = $i; break }
            }
            Write-Status "UMBRA blackshift is ready and selected: $UmbraExe"
        } else {
            Write-Status "UMBRA install failed. See log: $($script:InstallLogPath)"
        }
    }

    if (-not $script:Session) { return }

    $session = $script:Session
    $p = $session.Process
    try {
        if ($p.HasExited) {
            Write-Log ("[{0}] Session exited with code {1}" -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $p.ExitCode)
            Write-Status "Session exited (code $($p.ExitCode)). Log: $($session.LogPath)"
            Close-SessionLog
            $script:Session = $null
        } elseif ($session.Deadline -and (Get-Date) -ge $session.Deadline) {
            Write-Status "Session length reached ($($session.Length)); stopping PID $($p.Id)."
            Write-Log "Session length reached ($($session.Length)); stopping PID $($p.Id)."
            try {
                [void]$p.CloseMainWindow()
                if (-not $p.WaitForExit(5000)) { $p.Kill() }
                Start-Sleep -Milliseconds 200
            } catch {
                Write-Status "Auto-stop warning: $($_.Exception.Message)"
                Write-Log "Auto-stop warning: $($_.Exception.Message)"
            }
            Close-SessionLog
            $script:Session = $null
        }
    } catch {
        Write-Status "Session monitor warning: $($_.Exception.Message)"
    }
})
$script:timer.Start()

$window.Add_Closed({
    $script:timer.Stop()
    if ($script:Session) {
        try {
            if (-not $script:Session.Process.HasExited) { $script:Session.Process.Kill() }
        } catch { }
        Close-SessionLog
        $script:Session = $null
    }
})
$null = $window.ShowDialog()
