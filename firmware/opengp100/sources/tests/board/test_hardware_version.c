/* board/hardware_version.h: which of the two boards the firmware starts the converter for. */
#include <stdio.h>
#include <string.h>

#include "board/hardware_version.h"

static int check(const char *text, bool expected)
{
    uint8_t field[GP100_HARDWARE_VERSION_BYTES] = {0};
    memcpy(field, text, strlen(text));
    if (gp100_hardware_is_v1(field, sizeof(field)) != expected) {
        fprintf(stderr, "wrong board for \"%s\"\n", text);
        return 1;
    }
    return 0;
}

int main(void)
{
    uint8_t erased[GP100_HARDWARE_VERSION_BYTES];
    int failures = 0;

    failures += check("V1.0.0", true);   /* the pedals OpenGP100 was made on */
    failures += check("v1.0.0", true);
    failures += check("V1.2.3", true);
    failures += check("V10.0.0", true);
    failures += check("V0.9.9", false);
    failures += check("V", false);
    failures += check("1.0.0", false);
    failures += check("", false);
    memset(erased, 0xff, sizeof(erased)); /* GitHub #53 */
    failures += gp100_hardware_is_v1(erased, sizeof(erased)) ? 1 : 0;
    erased[0] = 'V';
    failures += gp100_hardware_is_v1(erased, sizeof(erased)) ? 1 : 0;
    failures += gp100_hardware_is_v1(erased, 0u) ? 1 : 0;
    return failures;
}
