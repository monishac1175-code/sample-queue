# External display API update

Shared endpoint: https://aislyntech.com/Asy/25-update.php

The application sends HTTP POST form fields `department`, `now`, and `next`
after successful visitor registration and staff queue actions. The API must
return JSON with `status: success`. API failures are logged and do not stop
local queue operations.

Check the Flask terminal for `[EXTERNAL API] Updated ...` messages.
