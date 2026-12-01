// Used only when DB-IP cannot place the client. Highest q wins; ties keep header order.
// Written for njs 0.8 (Ubuntu 24.04), which lacks for...of.
function preferred(r) {
    var header = r.headersIn['Accept-Language'] || '';
    var parts = header.toLowerCase().split(',');
    var best = 'en';
    var weight = 0;
    for (var i = 0; i < parts.length; i++) {
        var match = /^\s*(zh|en)(?:-[a-z0-9-]+)?\s*(?:;\s*q\s*=\s*(0(?:\.\d{0,3})?|1(?:\.0{0,3})?))?\s*$/.exec(parts[i]);
        if (!match) continue;
        var q = match[2] === undefined ? 1 : Number(match[2]);
        if (q > weight) {
            best = match[1];
            weight = q;
        }
    }
    return best;
}
export default { preferred };
