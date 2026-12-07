def expected_even_zero_parity(data_bits):
    zero_count = data_bits.count("0")
    return "0" if zero_count % 2 == 1 else "1"


def parity_valid(block, data_bit_count=12):
    if len(block) != data_bit_count + 1:
        return False

    if any(symbol not in ("0", "1") for symbol in block):
        return False

    data = block[:data_bit_count]
    received = block[data_bit_count]

    return received == expected_even_zero_parity(data)
