<?php

/**
 * Disposable real-WordPress update smoke test. Requires PHP CLI with Phar and
 * PDO SQLite, unzip, and local WordPress, SQLite integration, and WP-CLI files.
 *
 * php tests/fixtures/wp_updates.php /path/to/wordpress.zip /path/to/sqlite.zip /path/to/wp-cli.phar
 *
 * Creates a fresh temporary site and supplies both packages locally. The
 * fixture's must-use plugin blocks all outbound WordPress HTTP requests.
 */

if ( defined( 'ABSPATH' ) ) {
    add_filter( 'pre_http_request', static function () {
        return new WP_Error( 'fixture_network_disabled', 'External requests are disabled in this test.' );
    } );
    add_filter( 'pre_site_transient_update_plugins', static function () {
        return (object) array( 'response' => array( 'fixture-plugin/fixture-plugin.php' => (object) array(
            'new_version' => '2.0.0',
            'package'     => 'https://stage.example.test/fixture-plugin.zip',
        ) ) );
    } );
    add_filter( 'pre_site_transient_update_themes', static function () {
        return (object) array( 'response' => array( 'fixture-theme' => array(
            'new_version' => '2.0.0',
            'package'     => 'https://stage.example.test/fixture-theme.zip',
        ) ) );
    } );
    add_filter( 'upgrader_pre_download', static function ( $response, $url ) {
        $packages = array(
            'https://stage.example.test/fixture-plugin.zip' => 'fixture-plugin.zip',
            'https://stage.example.test/fixture-theme.zip'  => 'fixture-theme.zip',
        );
        if ( ! isset( $packages[ $url ] ) ) {
            return new WP_Error( 'fixture_package_unavailable', 'Fixture package unavailable.' );
        }
        $temporary = wp_tempnam( $packages[ $url ] );
        return copy( dirname( ABSPATH ) . '/' . $packages[ $url ], $temporary ) ? $temporary : false;
    }, 10, 2 );
    return;
}

if ( PHP_SAPI !== 'cli' || $argc !== 4 || ! is_file( $argv[1] ) || ! is_file( $argv[2] ) || ! is_file( $argv[3] ) ) {
    fwrite( STDERR, "Usage: php tests/fixtures/wp_updates.php wordpress.zip sqlite.zip wp-cli.phar\n" );
    exit( 1 );
}

function fixture_command( $command ) {
    $process = proc_open( $command, array( 0 => array( 'file', '/dev/null', 'r' ), 1 => array( 'pipe', 'w' ), 2 => STDERR ), $pipes );
    if ( ! is_resource( $process ) ) {
        throw new RuntimeException( 'Could not start the fixture command.' );
    }
    $stdout = stream_get_contents( $pipes[1] );
    fclose( $pipes[1] );
    if ( 0 !== proc_close( $process ) ) {
        throw new RuntimeException( 'Fixture subprocess failed.' );
    }
    return trim( $stdout );
}

$fixture = sys_get_temp_dir() . '/jump-os-wp-updates-' . bin2hex( random_bytes( 6 ) );
if ( ! mkdir( $fixture, 0700 ) ) {
    throw new RuntimeException( 'Could not create a disposable site.' );
}
register_shutdown_function( static function () use ( $fixture ) {
    $entries = new RecursiveIteratorIterator(
        new RecursiveDirectoryIterator( $fixture, FilesystemIterator::SKIP_DOTS ),
        RecursiveIteratorIterator::CHILD_FIRST
    );
    foreach ( $entries as $entry ) {
        if ( $entry->isDir() && ! $entry->isLink() ) {
            rmdir( $entry->getPathname() );
        } else {
            unlink( $entry->getPathname() );
        }
    }
    rmdir( $fixture );
} );
$site = $fixture . '/wordpress';
$content = $site . '/wp-content';
fixture_command( array( 'unzip', '-q', $argv[1], '-d', $fixture ) );
fixture_command( array( 'unzip', '-q', $argv[2], '-d', $content . '/plugins' ) );
copy( $content . '/plugins/sqlite-database-integration/db.copy', $content . '/db.php' );
mkdir( $content . '/plugins/jump-os-wordpress-agent-bridge' );
$plugin_file = 'jump-os-wordpress-agent-bridge/jump-os-wordpress-agent-bridge.php';
copy( dirname( __DIR__, 2 ) . '/wordpress-plugin/' . $plugin_file, $content . '/plugins/' . $plugin_file );
mkdir( $content . '/mu-plugins' );
copy( __FILE__, $content . '/mu-plugins/update-fixture.php' );

$extensions = array(
    'plugin' => array( 'fixture-plugin', 'fixture-plugin.php', "<?php\n/*\nPlugin Name: Fixture Plugin\nVersion: %s\n*/\n" ),
    'theme'  => array( 'fixture-theme', 'style.css', "/*\nTheme Name: Fixture Theme\nVersion: %s\n*/\n" ),
);
foreach ( $extensions as $type => list( $name, $file, $header ) ) {
    $installed = $content . '/' . $type . 's/' . $name;
    mkdir( $installed );
    file_put_contents( $installed . '/' . $file, sprintf( $header, '1.0.0' ) );
    $archive = new PharData( $fixture . '/' . $name . '.zip', 0, null, Phar::ZIP );
    $archive[ $name . '/' . $file ] = sprintf( $header, '2.0.0' );
    if ( 'theme' === $type ) {
        file_put_contents( $installed . '/index.php', "<?php echo 'fixture theme';\n" );
        $archive[ $name . '/index.php' ] = "<?php echo 'updated fixture theme';\n";
    }
}

file_put_contents( $site . '/wp-config.php', <<<'CONFIG'
<?php
define( 'DB_NAME', 'fixture' );
define( 'DB_USER', '' );
define( 'DB_PASSWORD', '' );
define( 'DB_HOST', 'localhost' );
define( 'DB_CHARSET', 'utf8mb4' );
define( 'DB_COLLATE', '' );
define( 'WP_HOME', 'https://stage.example.test' );
define( 'WP_SITEURL', 'https://stage.example.test' );
define( 'FS_METHOD', 'direct' );
define( 'JUMP_OS_MANAGED_SITE', array(
    'tenant_id'   => 'fixture-staging',
    'environment' => 'staging',
    'site_url'    => 'https://stage.example.test',
    'operations'  => array(
        'plugin-update' => array( 'kind' => 'plugin-update', 'target' => 'fixture-plugin/fixture-plugin.php' ),
        'theme-update'  => array( 'kind' => 'theme-update', 'target' => 'fixture-theme' ),
    ),
) );
$table_prefix = 'wp_fixture_';
if ( ! defined( 'ABSPATH' ) ) {
    define( 'ABSPATH', __DIR__ . '/' );
}
require_once ABSPATH . 'wp-settings.php';
CONFIG
);

$wp = static function ( ...$args ) use ( $argv, $site ) {
    $command = array( PHP_BINARY );
    if ( php_ini_loaded_file() ) {
        array_push( $command, '-c', php_ini_loaded_file() );
    }
    return fixture_command( array_merge( $command, array( $argv[3], '--path=' . $site, '--quiet' ), $args ) );
};
$wp( 'core', 'install', '--url=https://stage.example.test', '--title=Fixture', '--admin_user=fixture-admin',
    '--admin_password=' . bin2hex( random_bytes( 24 ) ), '--admin_email=fixture@example.test', '--skip-email' );
$wp( 'plugin', 'activate', 'jump-os-wordpress-agent-bridge', 'fixture-plugin' );
$wp( 'theme', 'activate', 'fixture-theme' );
echo 'WordPress ', $wp( 'core', 'version' ), "\n";
foreach ( $extensions as $type => list( $name, $file, $header ) ) {
    $operation = $type . '-update';
    $receipt = json_decode( $wp( 'jump-os', 'lifecycle', $operation ), true, 512, JSON_THROW_ON_ERROR );
    $target = 'plugin' === $type ? $name . '/' . $file : $name;
    if ( $receipt !== array(
        'ok' => true, 'tenant_id' => 'fixture-staging', 'operation' => $operation, 'kind' => $operation, 'target' => $target,
    ) ) {
        throw new RuntimeException( 'Unexpected lifecycle receipt.' );
    }
    $version = $wp( $type, 'get', $name, '--field=version' );
    $wp( $type, 'is-active', $name );
    if ( '2.0.0' !== $version ) {
        throw new RuntimeException( 'The fixture extension version did not change.' );
    }
    echo $operation, ' ', $target, ' ', $version, " active\n";
}
