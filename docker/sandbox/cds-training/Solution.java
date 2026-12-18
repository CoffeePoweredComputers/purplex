import java.util.*; class Solution {
    // Training input for the javac AppCDS archive built in ../Dockerfile.
    // It mimics a student solution so javac loads the classes it needs for
    // typical ones: generics, collections, lambdas, streams, arrays, strings.
    public static int countVowels(String s) {
        int n = 0;
        for (char c : s.toLowerCase().toCharArray()) {
            if ("aeiou".indexOf(c) >= 0) {
                n++;
            }
        }
        return n;
    }

    public static double average(int[] values) {
        if (values.length == 0) {
            return 0.0;
        }
        long total = 0;
        for (int v : values) {
            total += v;
        }
        return (double) total / values.length;
    }

    public static boolean isPalindrome(String s) {
        StringBuilder sb = new StringBuilder(s).reverse();
        return sb.toString().equals(s);
    }

    public static List<Integer> evens(List<Integer> xs) {
        List<Integer> out = new ArrayList<>();
        xs.stream().filter(x -> x % 2 == 0).forEach(out::add);
        return out;
    }

    public static String[] sortedWords(String text) {
        String[] words = text.trim().split("\\s+");
        Arrays.sort(words, Comparator.comparing(String::length).thenComparing(w -> w));
        return words;
    }

    public static Map<Character, Integer> letterCounts(String s) {
        Map<Character, Integer> counts = new HashMap<>();
        for (int i = 0; i < s.length(); i++) {
            counts.merge(s.charAt(i), 1, Integer::sum);
        }
        return counts;
    }
}
