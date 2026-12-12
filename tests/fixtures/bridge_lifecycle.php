<?php

// Exercise the bridge's WP-CLI and REST adapters with local fixtures and minimal WordPress API doubles.
list( , $bridge, $site, $operation, $scenario ) = $argv;
define( 'ABSPATH', $site . '/' );
define( 'WP_PLUGIN_DIR', $site . '/wp-content/plugins' );
define( 'WP_CLI', true );

$fixture_operations = array();
foreach ( array( 'plugin-activate', 'plugin-deactivate', 'plugin-update', 'theme-activate', 'theme-deactivate', 'theme-update' ) as $kind ) {
    $fixture_operations[ $kind ] = array(
        'kind'   => $kind,
        'target' => strpos( $kind, 'plugin-' ) === 0 ? 'fixture-plugin/fixture-plugin.php' : 'fixture-theme',
    );
}
$fixture_operations['theme-deactivate']['fallback'] = 'fallback-theme';
if ( 'missing-fallback' === $scenario ) {
    $fixture_operations['theme-deactivate']['fallback'] = 'missing-theme';
}
if ( 'self-target' === $scenario ) {
    $fixture_operations['plugin-activate']['target'] = 'jump-os-wordpress-agent-bridge/jump-os-wordpress-agent-bridge.php';
}
if ( 'traversal' === $scenario ) {
    $fixture_operations['plugin-activate']['target'] = '../fixture-plugin.php';
}
if ( 'legacy' !== $scenario ) {
    define( 'JUMP_OS_MANAGED_SITE', 'invalid-policy' === $scenario ? false : array(
        'tenant_id'   => 'fixture-staging',
        'environment' => 'live' === $scenario ? 'live' : 'staging',
        'site_url'    => 'https://stage.example.test/',
        'operations'  => $fixture_operations,
    ) );
}

$fixture_plugin_active = in_array( $operation, array( 'plugin-deactivate', 'plugin-update' ), true );
$fixture_theme = in_array( $operation, array( 'theme-deactivate', 'theme-update' ), true ) && 'inactive-theme' !== $scenario
    ? 'fixture-theme' : 'fallback-theme';
$fixture_routes = array();
$fixture_filters = array();

class WP_CLI {
    public static $commands = array();
    public static $receipt;

    public static function add_command( $name, $callback, $options ) {
        self::$commands[ $name ] = $callback;
    }

    public static function error( $message ) {
        throw new RuntimeException( $message );
    }

    public static function line( $line ) {
        self::$receipt = json_decode( $line, true, 512, JSON_THROW_ON_ERROR );
    }
}

class WP_Error {
    public $code;

    public function __construct( $code, $message, $data = null ) {
        $this->code = $code;
    }
}

class WP_REST_Request extends ArrayObject {
    public function get_header( $header ) {
        return $this[ $header ] ?? null;
    }

    public function get_body() {
        return $this['body'] ?? '';
    }
}

class WP_REST_Server {
    const READABLE = 'GET';
    const CREATABLE = 'POST';
}

class Fixture_Theme {
    private $slug;

    public function __construct( $slug ) {
        $this->slug = $slug;
    }

    public function exists() {
        return is_file( get_theme_root() . '/' . $this->slug . '/style.css' );
    }

    public function errors() {
        return false;
    }

    public function get_template() {
        return $this->slug;
    }

    public function get( $key ) {
        return trim( file_get_contents( get_theme_root() . '/' . $this->slug . '/style.css' ) );
    }
}

class Automatic_Upgrader_Skin {}

class Plugin_Upgrader {
    public function __construct( $skin ) {}

    public function bulk_upgrade( $targets ) {
        $target = $targets[0];
        $result = fixture_update( $this, 'plugin', $target, dirname( $target ), basename( $target ), WP_PLUGIN_DIR );
        return array( $target => $result ? array( 'destination' => WP_PLUGIN_DIR . '/' . dirname( $target ) ) : false );
    }
}

class Theme_Upgrader {
    public function __construct( $skin ) {}

    public function upgrade( $target ) {
        return fixture_update( $this, 'theme', $target, $target, 'style.css', get_theme_root() );
    }
}

function fixture_update( $upgrader, $kind, $target, $directory, $entry, $root ) {
    global $scenario, $fixture_filters;
    if ( 'package-failure' === $scenario ) {
        echo ABSPATH . 'private provider output';
        return false;
    }
    $working = ABSPATH . 'unpacked/';
    $source = $working . ( 'unapproved-archive-root' === $scenario ? 'another-plugin' : $directory ) . '/';
    $extra = 'theme' === $kind ? array( 'type' => $kind, $kind => $target ) : array( $kind => $target );
    foreach ( $fixture_filters['upgrader_source_selection'] as $filter ) {
        $source = $filter( $source, $working, $upgrader, $extra );
    }
    return ! is_wp_error( $source ) && copy( $source . $entry, $root . '/' . $directory . '/' . $entry );
}

function add_action( $name, $callback ) {}
function add_filter( $name, $callback, $priority, $args ) { $GLOBALS['fixture_filters'][ $name ][ $priority ] = $callback; }
function remove_filter( $name, $callback, $priority ) { unset( $GLOBALS['fixture_filters'][ $name ][ $priority ] ); }
function wp_parse_args( $input, $defaults ) { return array_merge( $defaults, $input ); }
function validate_file( $path ) { return 0; }
function rest_ensure_response( $response ) { return $response; }
function is_wp_error( $result ) { return $result instanceof WP_Error; }
function wp_check_password( $token, $hash ) { return $token === $hash; }
function wp_json_encode( $value ) { return json_encode( $value ); }
function untrailingslashit( $value ) { return rtrim( $value, '/\\' ); }
function is_multisite() { return 'multisite' === $GLOBALS['scenario']; }
function get_theme_root( $slug = '' ) { return ABSPATH . 'wp-content/themes'; }
function wp_get_theme( $slug, $root ) { return new Fixture_Theme( $slug ); }
function get_stylesheet() { return $GLOBALS['fixture_theme']; }
function validate_theme_requirements( $slug ) { return true; }
function switch_theme( $slug ) { $GLOBALS['fixture_theme'] = $slug; }
function plugin_basename( $file ) { return 'jump-os-wordpress-agent-bridge/' . basename( $file ); }
function validate_plugin( $plugin ) { return 0; }
function is_plugin_active( $plugin ) { return $GLOBALS['fixture_plugin_active']; }
function activate_plugin( $plugin, $redirect, $network, $silent ) { $GLOBALS['fixture_plugin_active'] = true; }
function deactivate_plugins( $plugin, $silent, $network ) { $GLOBALS['fixture_plugin_active'] = false; }
function wp_is_file_mod_allowed( $context ) { return true; }
function get_filesystem_method( $credentials, $root ) { return 'nonlocal-filesystem' === $GLOBALS['scenario'] ? 'ftpext' : 'direct'; }
function wp_http_validate_url( $url ) { return true; }

function register_rest_route( $namespace, $route, $options ) {
    $GLOBALS['fixture_routes'][ $route ] = $options;
}

function get_option( $key, $default = false ) {
    if ( 'siteurl' === $key ) {
        return 'foreign-site' === $GLOBALS['scenario'] ? 'https://foreign.example.test' : 'https://stage.example.test';
    }
    return array(
        'viewer_token_hash'   => 'fixture-viewer',
        'operator_token_hash' => 'fixture-operator',
        'allowed_plugins'     => array( 'fixture-plugin/fixture-plugin.php' ),
    );
}

function get_plugin_data( $file, $markup, $translate ) {
    return array( 'Version' => trim( file_get_contents( $file ) ) );
}

function get_site_transient( $key ) {
    if ( 'no-pending-update' === $GLOBALS['scenario'] ) {
        return false;
    }
    $update = array( 'new_version' => '2.0.0', 'package' => 'https://packages.example.test/fixture.zip' );
    if ( 'update_plugins' === $key ) {
        return (object) array( 'response' => array( 'fixture-plugin/fixture-plugin.php' => (object) $update ) );
    }
    return (object) array( 'response' => array( 'fixture-theme' => $update ) );
}

require $bridge;
Jump_OS_WordPress_Agent_Bridge::register_routes();
$capabilities = $fixture_routes['/capabilities'];
$viewer_errors = array();
foreach ( array( 'anonymous' => null, 'viewer' => 'Bearer fixture-viewer' ) as $role => $header ) {
    $permission = call_user_func( $capabilities['permission_callback'], new WP_REST_Request( array( 'authorization' => $header ) ) );
    $viewer_errors[ $role ] = is_wp_error( $permission ) ? $permission->code : null;
}
$rest_route = '/operations/(?P<operation>[a-z][a-z0-9-]{0,63})';
$rest_request = new WP_REST_Request( array( 'authorization' => 'Bearer fixture-operator', 'operation' => $operation ) );
$rest_result = Jump_OS_WordPress_Agent_Bridge::run_operation( $rest_request );
$error = null;
if ( 'legacy' !== $scenario ) {
    try {
        $args = 'extra-argument' === $scenario ? array( $operation, 'another-target' ) : array( $operation );
        $options = 'extra-option' === $scenario ? array( 'target' => 'another-target' ) : array();
        call_user_func( WP_CLI::$commands['jump-os lifecycle'], $args, $options );
    } catch ( RuntimeException $exception ) {
        $error = $exception->getMessage();
    }
}

echo wp_json_encode( array(
    'operations'        => call_user_func( $capabilities['callback'] )['operations'],
    'viewer_errors'     => $viewer_errors,
    'has_rest_mutations' => isset( $fixture_routes[ $rest_route ] ),
    'direct_rest_error' => is_wp_error( $rest_result ) ? $rest_result->code : null,
    'receipt'           => WP_CLI::$receipt,
    'error'             => $error,
    'plugin_active'     => $fixture_plugin_active,
    'theme'             => $fixture_theme,
    'plugin_version'    => get_plugin_data( WP_PLUGIN_DIR . '/fixture-plugin/fixture-plugin.php', false, false )['Version'],
    'theme_version'     => wp_get_theme( 'fixture-theme', get_theme_root() )->get( 'Version' ),
) );
