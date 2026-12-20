/* Tiny helper so Python does not have to call libei's varargs bind function. */
#include <libei.h>

void vp_ei_bind(struct ei_seat *seat)
{
	ei_seat_bind_capabilities(
		seat,
		EI_DEVICE_CAP_POINTER,
		EI_DEVICE_CAP_POINTER_ABSOLUTE,
		EI_DEVICE_CAP_KEYBOARD,
		EI_DEVICE_CAP_SCROLL,
		EI_DEVICE_CAP_BUTTON,
		NULL);
}
