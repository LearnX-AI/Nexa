<?php
namespace local_nexa_integration;

defined('MOODLE_INTERNAL') || die();

/**
 * Signed school identity assertion for the NEXA chat (NEXA-M5-005).
 *
 * Tells the school's NEXA node who the signed-in user is and what role the LMS
 * gives them, for a few minutes, signed (HS256) with a key shared with that node
 * only. The node accepts each assertion once and trusts no email in the URL.
 * Same format as v1/identity/assertion.py.
 */
class assertion {

    /** Lifetime in seconds; the node refuses anything longer than 600. */
    const TTL = 300;

    /**
     * base64url without padding.
     *
     * @param string $s
     * @return string
     */
    public static function b64(string $s): string {
        return rtrim(strtr(base64_encode($s), '+/', '-_'), '=');
    }

    /**
     * The NEXA role for a user, as this LMS sees them: site administrators are school
     * admins; anyone holding a teaching or managing role anywhere is a teacher; everyone
     * else is a student.
     *
     * @param \stdClass $user
     * @return string[]
     */
    public static function roles_for(\stdClass $user): array {
        global $DB;
        if (is_siteadmin($user)) {
            return ['school_admin'];
        }
        $sql = "SELECT 1
                  FROM {role_assignments} ra
                  JOIN {role} r ON r.id = ra.roleid
                 WHERE ra.userid = :userid
                   AND r.archetype IN ('editingteacher', 'teacher', 'manager', 'coursecreator')";
        return $DB->record_exists_sql($sql, ['userid' => $user->id]) ? ['teacher'] : ['student'];
    }

    /**
     * A signed assertion for this user.
     *
     * @param \stdClass $user
     * @param string $key 64 hex characters (or raw text)
     * @param string $schoolid this school's NEXA school id, e.g. hutjena
     * @return string
     */
    public static function make(\stdClass $user, string $key, string $schoolid): string {
        global $CFG;
        $now = time();
        $claims = [
            'iss' => 'moodle:' . $CFG->wwwroot,
            'aud' => 'nexa-school:' . $schoolid,
            'sub' => 'moodle:' . $user->id,
            'email' => \core_text::strtolower(trim($user->email)),
            'name' => fullname($user),
            'roles' => self::roles_for($user),
            'school_id' => $schoolid,
            'iat' => $now,
            'nbf' => $now,
            'exp' => $now + self::TTL,
            'jti' => bin2hex(random_bytes(12)),
        ];
        $head = self::b64(json_encode(['alg' => 'HS256', 'typ' => 'JWT']));
        $body = self::b64(json_encode($claims, JSON_UNESCAPED_SLASHES | JSON_UNESCAPED_UNICODE));
        $k = preg_match('/^[0-9a-fA-F]{64}$/', $key) ? hex2bin($key) : $key;
        return $head . '.' . $body . '.' . self::b64(hash_hmac('sha256', $head . '.' . $body, $k, true));
    }
}
