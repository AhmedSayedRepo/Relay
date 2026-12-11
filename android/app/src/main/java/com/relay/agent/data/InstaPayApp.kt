package com.relay.agent.data

/**
 * InstaPay Egypt's package on Google Play (Egyptian Banks Company). Only it:
 * Android gives one package name to one app, so another app cannot post as
 * InstaPay, while a look-alike name (com.x.instapay) would pass a "contains
 * instapay" check.
 */
object InstaPayApp {
    private val PACKAGES = setOf("com.egyptianbanks.instapay")

    fun isInstaPay(packageName: String?): Boolean = packageName in PACKAGES
}
