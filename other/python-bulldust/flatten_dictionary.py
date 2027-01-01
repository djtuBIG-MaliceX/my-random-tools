
def flatten_dictionary(field_dict, parent_key=None):
    """
    Flatten a given input dictionary where all nested levels of data are promoted to the top by
    appending child keys to their key name.

    :param field_dict: a dictionary object where it can contain values or dictionaries.
    :param parent_key: (optional) this will contain the parent identifier string where recursively called.
    :return:
    """
    new_field_dict = dict()
    field_keys = field_dict.keys()
    field_keys.sort()

    for field_key in field_keys:
        field_value = field_dict[field_key]
        field_name = ("{}.{}".format(parent_key, field_key) if (parent_key is not None)
                      else field_key)

        # Handle fields where nested values exist for a field.
        nested_dict = (flatten_dictionary(field_value, field_name) if isinstance(field_value, dict)
                       else (flatten_dictionary({i: field_value[i] for i in range(len(field_value))}, field_name)
                            if isinstance(field_value, list)
                            else None))

        # Now add them to the test vector list as required.
        if nested_dict is not None:
            nested_keys = nested_dict.keys()
            nested_keys.sort()
            for nested_field_name in nested_keys:
                nested_field_value = nested_dict[nested_field_name]
                new_field_dict[nested_field_name] = nested_field_value
        else:
            new_field_dict[field_name] = field_value

    return new_field_dict


def scaffold_dictionary(field_dict):
    """
    Essentially a reverse operation of flatten_dictionary. Useful for reusing field lists.

    :param field_dict: a dictionary object where it contains values all at one depth.
    :return: a dictionary with all child items expanded out to nested dictionaries.

             If recursing however, this may occasionally return a sequential list based on compatible dictionaries
             with numeric indices with the correct sequence of elements.

             eg: {'0': 'foo':, '1': 'bar', '2': 'son'} ==> ['foo', 'bar', 'son']
    """

    field_dict = dict(field_dict)  # ensure copy is used in isolation as we'll mutate..
    new_field_dict = dict()
    field_keys = field_dict.keys()
    field_keys.sort()

    for each_key in field_keys:
        field_value = field_dict[each_key]
        processed_key = str(each_key)
        current_key = None
        current_subkey = None

        # step through each generation of keys one depth level at a time.
        # descendants will be addressed in recursion calls.
        for i in range(len(processed_key)):
            # next child key is an array element
            if processed_key[i] == "[":
                current_key = processed_key[:i]

                # all subscripts WILL be integers, otherwise the key is written wrong and should be using . instead!
                start_subscript_index = i + 1
                end_subscript_index = processed_key.index("]")
                current_subkey = int(processed_key[start_subscript_index : end_subscript_index])

                # reserve the remainder descendant keys to be processed later in a recursive call
                if len(processed_key[end_subscript_index:]) > 1:
                    current_subkey = "{}.{}".format(current_subkey, processed_key[end_subscript_index + 2:])
                break
            # next child key is a dictionary
            elif processed_key[i] == ".":
                split_work = processed_key.split(".", 1)
                if len(split_work) > 1:
                    current_key, current_subkey = split_work
                else:
                    current_key = split_work[0]
                break

        if current_subkey is not None:
            if current_key.isdigit():
                current_key = int(current_key)
            if current_key not in new_field_dict:
                new_field_dict[current_key] = dict()
            new_field_dict[current_key][current_subkey] = field_value
        else:
            new_field_dict[each_key] = field_value

    # Recursively scaffold each dictionary on each depth level before returning back to the caller.
    all_digits = True
    highest_digit = -1
    for each_key, each_item in new_field_dict.items():
        if isinstance(each_item, dict):
            new_field_dict[each_key] = scaffold_dictionary(each_item)

        # validate the keys can safely converted to a sequential list.
        all_digits &= str(each_key).isdigit()
        if all_digits:
            next_digit = int(each_key)
            if next_digit > highest_digit:
                highest_digit = next_digit

    # If the dictionary all has digits and its elements fit in correct sequential order, turn it into a list instead.,
    if all_digits and highest_digit == (len(new_field_dict) - 1):
        digit_keys = new_field_dict.keys()
        digit_keys.sort()
        new_list = []

        for k in digit_keys:
            i = int(k)
            if len(new_list) <= i:
                # Pre-populate missing list elements if the array index keys are out of order
                # and the current element is ahead of the current length boundary.
                while len(new_list) <= i:
                    new_list.append(None)
            new_list[i] = new_field_dict[k]
        new_field_dict = new_list

    return new_field_dict


def query_nested_field_in_message(each_msg, long_key_string):
    """
    Sometimes we might want to query a nested field but we don't want to iterate through dictioanries.
    This helper makes it easy to pull out a child/descendant field value from a dictionary type.
    :param each_msg: ILCMessage object
    :param long_key_string: key string
                            eg: 'operationalSMWD.shipsHeading.reference', 'field.subfield[2]', 'other.field.1' etc.
    :return: the respective value of a given field where it exists, otherwise None.
    """

    # Note that this can be slow.
    working_keys = long_key_string.replace("[", ".").replace("].", ".").replace("]", ".").split(".")

    if each_msg.decoded_message is None:
        return
    copy_working_keys = list(working_keys)
    key = copy_working_keys.pop(0)
    field_val = None
    # have to use readable_fields since it's self-managed to always use dictionaries for nested data
    if key in each_msg.readable_fields:
        field_val = each_msg.readable_fields[key]
        while len(copy_working_keys) > 0:
            key = copy_working_keys.pop(0)
            if isinstance(field_val, dict) and key in field_val:
                field_val = field_val[key]
            else:
                return
    return field_val