
## linux low level tweaks (python)
Write a qt6 app in python that has several entries with labels on center.
Entries will include:

### EFI
Will add/remove boot entries via gui via `efibootmgr` command.

### Grub
Tweak options of grub config formerly known as /etc/default/grub and can apply them too.
Note that it can also choose grub theme to activate which is include in the grub config anyway.
It can also reorder entries. in the config output(which is not meant for humans to edit by hand)
og grub, known as /boot/grub/grub.cfg, there are entries listed, when we reorder entries, and we
apply it, it will update this file's entries correctly.

### Plymouth
Can select active theme. Can install a theme from folder. Can remove themes from system too.
It can also preview themes.


One of the common things that these will have is that they will be recoverable and also there
will be `apply` button instead of directly doing everything, just like gparted's philosophy.
