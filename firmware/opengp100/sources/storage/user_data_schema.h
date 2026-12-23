#ifndef GP100_USER_DATA_SCHEMA_H
#define GP100_USER_DATA_SCHEMA_H

/* What a backup holds, and in which sectors. Change it only with a codec for the updater (tools/user_data_v2.py).
 * 2: presets up to P198 (GP100_PRESET_STORE2_BASE); 1 and 2 read each other's flash (user_backup.py, SAME_PLACES). */
#define GP100_USER_DATA_SCHEMA 2u

#endif
