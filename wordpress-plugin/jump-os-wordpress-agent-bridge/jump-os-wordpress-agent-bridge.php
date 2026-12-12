<?php
/**
 * Plugin Name: Jump OS WordPress Agent Bridge
 * Description: Tenant-scoped, token-authenticated capabilities for approved human and AI operators.
 * Version: 0.4.0-rc.1
 * Requires at least: 6.0
 * Requires PHP: 7.4
 * Author: Christopher Amaya
 * License: MIT
 * License URI: https://opensource.org/license/mit
 * Text Domain: jump-os-wordpress-agent-bridge
 */

defined( 'ABSPATH' ) || exit;

final class Jump_OS_WordPress_Agent_Bridge {
    const OPTION = 'jump_os_agent_bridge_settings';
    const REST_NAMESPACE = 'jump-os-agent/v1';

    public static function boot() {
        add_action( 'rest_api_init', array( __CLASS__, 'register_routes' ) );
        add_action( 'admin_menu', array( __CLASS__, 'register_settings_page' ) );
        add_action( 'admin_init', array( __CLASS__, 'register_settings' ) );
        if ( defined( 'WP_CLI' ) && WP_CLI ) {
            WP_CLI::add_command( 'jump-os lifecycle', array( __CLASS__, 'run_managed_lifecycle' ), array(
                'shortdesc' => 'Run one configured lifecycle operation from the host.',
                'synopsis'  => '<operation>',
            ) );
        }
    }

    public static function settings() {
        $saved = get_option( self::OPTION, array() );
        return wp_parse_args(
            is_array( $saved ) ? $saved : array(),
            array(
                'viewer_token_hash'   => '',
                'operator_token_hash' => '',
                'allowed_plugins'     => array(),
            )
        );
    }

    public static function register_settings_page() {
        add_options_page(
            'Jump OS Agent Bridge',
            'Jump OS Agent Bridge',
            'manage_options',
            'jump-os-agent-bridge',
            array( __CLASS__, 'render_settings_page' )
        );
    }

    public static function register_settings() {
        register_setting(
            'jump_os_agent_bridge',
            self::OPTION,
            array( 'sanitize_callback' => array( __CLASS__, 'sanitize_settings' ) )
        );
    }

    public static function sanitize_settings( $input ) {
        $current = self::settings();
        $input = is_array( $input ) ? $input : array();
        $settings = $current;
        foreach ( array( 'viewer_token', 'operator_token' ) as $field ) {
            if ( ! empty( $input[ $field ] ) ) {
                $settings[ $field . '_hash' ] = wp_hash_password( (string) $input[ $field ] );
            }
        }
        $plugins = preg_split( '/\r\n|\r|\n/', (string) ( $input['allowed_plugins'] ?? '' ) );
        $settings['allowed_plugins'] = array_values( array_unique( array_filter( array_map( array( __CLASS__, 'valid_plugin_file' ), $plugins ) ) ) );
        return $settings;
    }

    public static function valid_plugin_file( $plugin ) {
        $plugin = trim( (string) $plugin );
        if ( ! preg_match( '#^[A-Za-z0-9_-]+/[A-Za-z0-9_.-]+\.php$#', $plugin ) || validate_file( $plugin ) !== 0 ) {
            return '';
        }
        return $plugin;
    }

    public static function render_settings_page() {
        if ( ! current_user_can( 'manage_options' ) ) {
            return;
        }
        $settings = self::settings();
        ?>
        <div class="wrap">
            <h1>Jump OS WordPress Agent Bridge</h1>
            <p>Create two long random tokens outside this screen. Entering a non-empty token replaces its stored hash; tokens are never displayed again.</p>
            <form method="post" action="options.php">
                <?php settings_fields( 'jump_os_agent_bridge' ); ?>
                <table class="form-table" role="presentation">
                    <tr><th scope="row"><label for="viewer_token">Viewer token</label></th><td><input id="viewer_token" name="<?php echo esc_attr( self::OPTION ); ?>[viewer_token]" type="password" class="regular-text" autocomplete="new-password" /><p class="description">Status and capability discovery only.</p></td></tr>
                    <tr><th scope="row"><label for="operator_token">Operator token</label></th><td><input id="operator_token" name="<?php echo esc_attr( self::OPTION ); ?>[operator_token]" type="password" class="regular-text" autocomplete="new-password" /><p class="description">Authorizes the explicitly listed activation operations in standalone mode.</p></td></tr>
                    <tr><th scope="row"><label for="allowed_plugins">Approved plugin files</label></th><td><textarea id="allowed_plugins" name="<?php echo esc_attr( self::OPTION ); ?>[allowed_plugins]" rows="8" class="large-text code"><?php echo esc_textarea( implode( "\n", $settings['allowed_plugins'] ) ); ?></textarea><p class="description">One installed plugin file per line, for example <code>elementor/elementor.php</code>. No wildcard or directory paths.</p></td></tr>
                </table>
                <?php submit_button(); ?>
            </form>
            <?php if ( self::is_managed() ) : ?>
                <p>Managed mode serves read-only REST requests. Lifecycle operations run through the host gateway.</p>
            <?php else : ?>
                <p>For updates, use the host gateway or the provider's backup-and-update workflow.</p>
            <?php endif; ?>
        </div>
        <?php
    }

    public static function register_routes() {
        register_rest_route( self::REST_NAMESPACE, '/capabilities', array(
            'methods'             => WP_REST_Server::READABLE,
            'permission_callback' => array( __CLASS__, 'viewer_permission' ),
            'callback'            => array( __CLASS__, 'capabilities' ),
        ) );
        register_rest_route( self::REST_NAMESPACE, '/status', array(
            'methods'             => WP_REST_Server::READABLE,
            'permission_callback' => array( __CLASS__, 'viewer_permission' ),
            'callback'            => array( __CLASS__, 'status' ),
        ) );
        if ( ! self::is_managed() ) {
            register_rest_route( self::REST_NAMESPACE, '/operations/(?P<operation>[a-z][a-z0-9-]{0,63})', array(
                'methods'             => WP_REST_Server::CREATABLE,
                'permission_callback' => array( __CLASS__, 'operator_permission' ),
                'callback'            => array( __CLASS__, 'run_operation' ),
                'args'                => array( 'operation' => array( 'sanitize_callback' => 'sanitize_key' ) ),
            ) );
        }
    }

    public static function viewer_permission( WP_REST_Request $request ) {
        return self::authorize( $request, 'viewer' );
    }

    public static function operator_permission( WP_REST_Request $request ) {
        return self::authorize( $request, 'operator' );
    }

    private static function authorize( WP_REST_Request $request, $required_role ) {
        $header = (string) $request->get_header( 'authorization' );
        if ( 0 !== stripos( $header, 'Bearer ' ) ) {
            return new WP_Error( 'jump_os_unauthorized', 'A bearer token is required.', array( 'status' => 401 ) );
        }
        $token = trim( substr( $header, 7 ) );
        $settings = self::settings();
        $role = '';
        if ( $token && ! empty( $settings['operator_token_hash'] ) && wp_check_password( $token, $settings['operator_token_hash'] ) ) {
            $role = 'operator';
        } elseif ( $token && ! empty( $settings['viewer_token_hash'] ) && wp_check_password( $token, $settings['viewer_token_hash'] ) ) {
            $role = 'viewer';
        }
        if ( ! $role || ( 'operator' === $required_role && 'operator' !== $role ) ) {
            return new WP_Error( 'jump_os_unauthorized', 'The supplied token is not authorized for this capability.', array( 'status' => 401 ) );
        }
        return true;
    }

    private static function operation_map() {
        $operations = array();
        foreach ( self::settings()['allowed_plugins'] as $plugin ) {
            $base = strtolower( pathinfo( $plugin, PATHINFO_FILENAME ) );
            $base = preg_replace( '/[^a-z0-9]+/', '-', $base );
            $base = trim( $base, '-' );
            $activate = 'plugin-' . $base . '-activate';
            if ( isset( $operations[ $activate ] ) ) {
                $activate .= '-' . substr( hash( 'sha256', $plugin ), 0, 8 );
            }
            $operations[ $activate ] = array( 'plugin' => $plugin, 'kind' => 'activate' );
        }
        ksort( $operations );
        return $operations;
    }

    public static function capabilities() {
        if ( self::is_managed() ) {
            return rest_ensure_response( array( 'ok' => true, 'mode' => 'host-managed', 'operations' => array() ) );
        }
        return rest_ensure_response( array(
            'ok'         => true,
            'operations' => array_map(
                static function ( $operation_id ) {
                    return array( 'id' => $operation_id, 'method' => 'POST', 'minimum_role' => 'operator' );
                },
                array_keys( self::operation_map() )
            ),
        ) );
    }

    public static function status() {
        if ( self::is_managed() ) {
            return rest_ensure_response( array( 'ok' => true, 'mode' => 'host-managed', 'wordpress_version' => get_bloginfo( 'version' ), 'plugins' => array() ) );
        }
        require_once ABSPATH . 'wp-admin/includes/plugin.php';
        $updates = get_site_transient( 'update_plugins' );
        $plugins = array();
        foreach ( self::settings()['allowed_plugins'] as $plugin ) {
            $absolute = WP_PLUGIN_DIR . '/' . $plugin;
            $installed = file_exists( $absolute );
            $data = $installed ? get_plugin_data( $absolute, false, false ) : array();
            $plugins[] = array(
                'file'           => $plugin,
                'installed'      => $installed,
                'active'         => $installed && is_plugin_active( $plugin ),
                'version'        => $installed ? (string) $data['Version'] : null,
                'pending_update' => is_object( $updates ) && isset( $updates->response[ $plugin ] ),
            );
        }
        return rest_ensure_response( array( 'ok' => true, 'wordpress_version' => get_bloginfo( 'version' ), 'plugins' => $plugins ) );
    }

    public static function run_operation( WP_REST_Request $request ) {
        if ( self::is_managed() ) {
            return new WP_Error( 'jump_os_operation_not_found', 'This operation is not available.', array( 'status' => 404 ) );
        }
        if ( $request->get_body() && '{}' !== trim( $request->get_body() ) ) {
            return new WP_Error( 'jump_os_arguments_forbidden', 'Operations accept no arguments.', array( 'status' => 400 ) );
        }
        $operation_id = (string) $request['operation'];
        $operation = self::operation_map()[ $operation_id ] ?? null;
        if ( ! $operation || 'activate' !== $operation['kind'] ) {
            return new WP_Error( 'jump_os_operation_not_found', 'This operation is not available.', array( 'status' => 404 ) );
        }
        $result = activate_plugin( $operation['plugin'], '', false, true );
        if ( is_wp_error( $result ) ) {
            return $result;
        }
        return rest_ensure_response( array( 'ok' => true, 'operation' => $operation_id, 'result' => array( 'plugin' => $operation['plugin'], 'active' => is_plugin_active( $operation['plugin'] ) ) ) );
    }

    private static function is_managed() {
        return defined( 'JUMP_OS_MANAGED_SITE' );
    }

    /**
     * The host wrapper verifies the pre-operation snapshot before invoking WP-CLI.
     */
    public static function run_managed_lifecycle( $args, $assoc_args ) {
        $config = self::is_managed() ? JUMP_OS_MANAGED_SITE : null;
        $id = count( $args ) === 1 ? reset( $args ) : null;
        if ( $assoc_args || ! is_string( $id ) || ! preg_match( '/\A[a-z][a-z0-9-]{0,63}\z/', $id )
            || ! self::valid_managed_staging( $config ) || ! isset( $config['operations'][ $id ] ) ) {
            WP_CLI::error( 'This managed lifecycle operation is unavailable.' );
            return;
        }
        $operation = $config['operations'][ $id ];
        if ( ! is_array( $operation ) || ! isset( $operation['kind'], $operation['target'] )
            || ! is_string( $operation['target'] ) || ! in_array( $operation['kind'], array(
                'plugin-activate', 'plugin-deactivate', 'plugin-update', 'theme-activate', 'theme-deactivate', 'theme-update',
            ), true ) ) {
            WP_CLI::error( 'This managed lifecycle operation is unavailable.' );
            return;
        }

        $previous_buffer_level = ob_get_level();
        ob_start();
        try {
            $ok = self::apply_lifecycle( $operation );
        } catch ( Throwable $error ) {
            $ok = false;
        } finally {
            while ( ob_get_level() > $previous_buffer_level ) {
                ob_end_clean();
            }
        }
        if ( ! $ok ) {
            WP_CLI::error( 'The managed lifecycle operation failed.' );
            return;
        }
        $receipt = array(
            'ok'        => true,
            'tenant_id' => $config['tenant_id'],
            'operation' => $id,
            'kind'      => $operation['kind'],
            'target'    => $operation['target'],
        );
        if ( 'theme-deactivate' === $operation['kind'] ) {
            $receipt['fallback'] = $operation['fallback'];
        }
        WP_CLI::line( wp_json_encode( $receipt ) );
    }

    private static function valid_managed_staging( $config ) {
        if ( ! is_array( $config ) || 'staging' !== ( $config['environment'] ?? null )
            || ! is_string( $config['tenant_id'] ?? null ) || ! preg_match( '/\A[a-z][a-z0-9-]{0,63}\z/', $config['tenant_id'] )
            || ! is_string( $config['site_url'] ?? null ) || ! is_array( $config['operations'] ?? null )
            || is_multisite() || ABSPATH . 'wp-content/plugins' !== untrailingslashit( WP_PLUGIN_DIR )
            || ABSPATH . 'wp-content/themes' !== untrailingslashit( get_theme_root() ) ) {
            return false;
        }
        $url = parse_url( $config['site_url'] );
        $site_url = get_option( 'siteurl' );
        return $url && ! empty( $url['host'] ) && in_array( $url['scheme'] ?? '', array( 'http', 'https' ), true )
            && ! isset( $url['user'] ) && ! isset( $url['pass'] ) && ! isset( $url['query'] ) && ! isset( $url['fragment'] )
            && is_string( $site_url ) && untrailingslashit( $site_url ) === untrailingslashit( $config['site_url'] );
    }

    private static function canonical_entry( $root, $directory, $file ) {
        clearstatcache( true );
        return realpath( $root ) === $root && is_dir( $root )
            && is_dir( $root . '/' . $directory ) && realpath( $root . '/' . $directory ) === $root . '/' . $directory
            && is_file( $root . '/' . $directory . '/' . $file )
            && realpath( $root . '/' . $directory . '/' . $file ) === $root . '/' . $directory . '/' . $file
            && ( stat( $root . '/' . $directory . '/' . $file )['nlink'] ?? 0 ) === 1;
    }

    private static function update_tree_is_local( $directory ) {
        $entries = new RecursiveIteratorIterator(
            new RecursiveDirectoryIterator( $directory, FilesystemIterator::SKIP_DOTS ),
            RecursiveIteratorIterator::SELF_FIRST
        );
        foreach ( $entries as $entry ) {
            if ( $entry->isLink() || ( ! $entry->isDir() && ! $entry->isFile() ) ) {
                return false;
            }
            if ( $entry->isFile() && ( stat( $entry->getPathname() )['nlink'] ?? 0 ) !== 1 ) {
                return false;
            }
        }
        return true;
    }

    private static function installed_theme( $root, $slug ) {
        if ( ! is_string( $slug ) || ! preg_match( '/\A[A-Za-z0-9_-]+\z/', $slug )
            || get_theme_root( $slug ) !== $root || ! self::canonical_entry( $root, $slug, 'style.css' ) ) {
            return false;
        }
        $theme = wp_get_theme( $slug, $root );
        $parent = $theme->get_template();
        return $theme->exists() && ! $theme->errors() && (
            $parent === $slug || ( is_string( $parent ) && preg_match( '/\A[A-Za-z0-9_-]+\z/', $parent )
                && get_theme_root( $parent ) === $root && self::canonical_entry( $root, $parent, 'style.css' ) )
        );
    }

    private static function apply_lifecycle( $operation ) {
        $target = $operation['target'];
        $kind = $operation['kind'];
        if ( 0 === strpos( $kind, 'plugin-' ) ) {
            require_once ABSPATH . 'wp-admin/includes/plugin.php';
            $root = untrailingslashit( WP_PLUGIN_DIR );
            $directory = dirname( $target );
            if ( self::valid_plugin_file( $target ) !== $target
                || 0 === strcasecmp( $directory, 'jump-os-wordpress-agent-bridge' )
                || 0 === strcasecmp( $directory, dirname( plugin_basename( __FILE__ ) ) )
                || ! self::canonical_entry( $root, $directory, basename( $target ) )
                || is_wp_error( validate_plugin( $target ) ) ) {
                return false;
            }
            if ( 'plugin-activate' === $kind ) {
                return ! is_wp_error( activate_plugin( $target, '', false, false ) ) && is_plugin_active( $target );
            }
            if ( 'plugin-deactivate' === $kind ) {
                deactivate_plugins( $target, false, false );
                return ! is_plugin_active( $target );
            }
            return self::update_extension( 'plugin', $target, $root, $directory, basename( $target ) );
        }

        $root = untrailingslashit( get_theme_root() );
        if ( ! self::installed_theme( $root, $target ) ) {
            return false;
        }
        if ( 'theme-update' === $kind ) {
            return self::update_extension( 'theme', $target, $root, $target, 'style.css' );
        }
        $next = $operation['fallback'] ?? null;
        if ( 'theme-activate' === $kind ) {
            $next = $target;
        } elseif ( $next === $target || get_stylesheet() !== $target || ! self::installed_theme( $root, $next ) ) {
            return false;
        }
        if ( get_stylesheet() !== $next ) {
            if ( is_wp_error( validate_theme_requirements( $next ) ) ) {
                return false;
            }
            switch_theme( $next );
        }
        return get_stylesheet() === $next;
    }

    private static function update_extension( $type, $target, $root, $directory, $entry ) {
        require_once ABSPATH . 'wp-admin/includes/file.php';
        require_once ABSPATH . 'wp-admin/includes/class-wp-upgrader.php';

        if ( ! wp_is_file_mod_allowed( 'jump_os_lifecycle' )
            || 'direct' !== get_filesystem_method( array(), ABSPATH )
            || 'direct' !== get_filesystem_method( array(), $root )
            || ! self::update_tree_is_local( $root . '/' . $directory ) ) {
            return false;
        }
        // WordPress supplies pending update metadata; callers never specify a package.
        $is_plugin = 'plugin' === $type;
        $updates = get_site_transient( $is_plugin ? 'update_plugins' : 'update_themes' );
        $update = (array) ( $updates->response[ $target ] ?? array() );
        $current = $is_plugin ? get_plugin_data( $root . '/' . $target, false, false )['Version']
            : wp_get_theme( $target, $root )->get( 'Version' );
        if ( empty( $update['new_version'] ) || ! is_string( $update['new_version'] )
            || ! is_string( $current ) || ! version_compare( $update['new_version'], $current, '>' )
            || ! is_string( $update['package'] ?? null ) || 'https' !== parse_url( $update['package'], PHP_URL_SCHEME )
            || ! wp_http_validate_url( $update['package'] ) ) {
            return false;
        }
        $guard_source = static function ( $source, $working, $upgrader, $details ) use ( $type, $target, $directory, $entry ) {
            if ( is_wp_error( $source ) ) {
                return $source;
            }
            if ( ( $details['type'] ?? $type ) !== $type || ( $details[ $type ] ?? null ) !== $target
                || untrailingslashit( $working ) . '/' . $directory !== untrailingslashit( $source )
                || ! self::canonical_entry( untrailingslashit( $working ), $directory, $entry )
                || ! self::update_tree_is_local( untrailingslashit( $source ) ) ) {
                return new WP_Error( 'jump_os_unexpected_archive', 'The update archive does not match the configured target.' );
            }
            return $source;
        };
        add_filter( 'upgrader_source_selection', $guard_source, PHP_INT_MAX, 4 );
        try {
            if ( $is_plugin ) {
                // The bulk API preserves activation state while the single-plugin API deactivates it.
                $active = is_plugin_active( $target );
                $skin = new class extends Automatic_Upgrader_Skin {
                    public $plugin_info = array();
                    public $plugin_active = false;
                };
                $upgrader = new Plugin_Upgrader( $skin );
                $results = $upgrader->bulk_upgrade( array( $target ) );
                $updated = is_array( $results[ $target ] ?? null ) && is_plugin_active( $target ) === $active;
            } else {
                $upgrader = new Theme_Upgrader( new Automatic_Upgrader_Skin() );
                $updated = true === $upgrader->upgrade( $target );
            }
            if ( ! $updated || ! self::canonical_entry( $root, $directory, $entry ) ) {
                return false;
            }
            $version = $is_plugin ? get_plugin_data( $root . '/' . $target, false, false )['Version']
                : wp_get_theme( $target, $root )->get( 'Version' );
            return $version === $update['new_version'];
        } finally {
            remove_filter( 'upgrader_source_selection', $guard_source, PHP_INT_MAX );
        }
    }
}

Jump_OS_WordPress_Agent_Bridge::boot();
