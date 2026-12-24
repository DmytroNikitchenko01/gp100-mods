/* The firmware's snprintf, in place of newlib-nano's: 0.4 KB instead of 2.2 KB, and no heap. It knows what the screens
 * write, and nothing else: %s %d %u %ld %lu %c %% with a sign (%+d), and %.1f to %.6f. newlib-nano prints nothing at all
 * for a %f unless its large float version is linked in.
 * Rounds as the C library does (to the nearest, halves to even), within +-2 000 000 000 / 10^digits. */
#include <stdarg.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>

typedef struct output {
    char *text;
    size_t size;
    size_t length; /* what the whole text needs, written or not */
} output_t;

static void put(output_t *output, char character)
{
    if (output->length + 1u < output->size) {
        output->text[output->length] = character;
    }
    ++output->length;
}

/* `digits` of them stand after a point. */
static void put_number(output_t *output, uint32_t value, unsigned digits)
{
    char reversed[12];
    unsigned count = 0u;

    do {
        reversed[count++] = (char)('0' + value % 10u);
        value /= 10u;
    } while (value != 0u || count <= digits);
    while (count > 0u) {
        put(output, reversed[--count]);
        if (count == digits && count > 0u) {
            put(output, '.');
        }
    }
}

int snprintf(char *text, size_t size, const char *format, ...)
{
    output_t output = {text, size, 0u};
    va_list arguments;

    va_start(arguments, format);
    for (; *format != '\0'; ++format) {
        unsigned digits = 0u;
        bool plus = false;
        bool negative = false;
        uint32_t number;

        if (*format != '%') {
            put(&output, *format);
            continue;
        }
        ++format;
        if (*format == '+') {
            plus = true;
            ++format;
        }
        if (*format == '.') {
            digits = (unsigned)(format[1] - '0');
            format += 2;
        }
        if (*format == 'l') { /* a long is an int here */
            ++format;
        }
        switch (*format) {
        case 's': {
            const char *string = va_arg(arguments, const char *);

            while (*string != '\0') {
                put(&output, *string++);
            }
            continue;
        }
        case 'd': {
            const int32_t value = va_arg(arguments, int);

            negative = value < 0;
            number = negative ? 0u - (uint32_t)value : (uint32_t)value;
            break;
        }
        case 'u':
            number = va_arg(arguments, unsigned);
            break;
        case 'f': {
            double value = va_arg(arguments, double);
            unsigned index;

            negative = __builtin_signbit(value) != 0;
            if (negative) {
                value = -value;
            }
            for (index = 0u; index < digits; ++index) {
                value *= 10.0;
            }
            number = (uint32_t)value;
            value -= (double)number;
            if (value > 0.5 || (value == 0.5 && (number & 1u) != 0u)) {
                ++number;
            }
            break;
        }
        case 'c':
            put(&output, (char)va_arg(arguments, int));
            continue;
        default: /* %% */
            put(&output, *format);
            continue;
        }
        if (negative || plus) {
            put(&output, negative ? '-' : '+');
        }
        put_number(&output, number, digits);
    }
    va_end(arguments);
    if (size != 0u) {
        text[output.length < size ? output.length : size - 1u] = '\0';
    }
    return (int)output.length;
}
